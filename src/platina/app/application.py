"""``App``: the configuration, the sealed registry and the runs of an application (design 4.1)."""

import os
import threading
import time
import weakref
from collections.abc import AsyncGenerator, Callable, Generator, Sequence
from contextlib import asynccontextmanager, contextmanager
from datetime import timedelta
from functools import partial
from inspect import iscoroutinefunction
from types import TracebackType
from typing import Any, Final, NamedTuple, Protocol, Self, cast
from uuid import uuid7

import anyio
import anyio.to_thread
from anyio.lowlevel import EventLoopToken, current_token

from platina.app.config import Pool, TxDefaults, query_budget, settings_of
from platina.app.observe import Plugin, observed, report_pass
from platina.app.reading import Consistency, Reader, Reads, SyncReader, prepared
from platina.app.registry import SealedRegistry, seal_modules
from platina.core.changes.bound import Bound, bound_arguments, bound_usecase
from platina.core.engine.commands import Command, Reply
from platina.core.engine.consume import Pass, consume
from platina.core.engine.journal import Journal
from platina.core.engine.reading import run_query
from platina.core.engine.result import RunResult
from platina.core.engine.run import RunId, Sources, run_usecase
from platina.core.errors import SealError, UsageError
from platina.core.model.queries import Query
from platina.core.plan.options import duration
from platina.core.plan.projections import ProjectionRecord
from platina.drivers.errors import Constraints
from platina.drivers.interface import AsyncSessionSource, SessionSource
from platina.drivers.psycopg import AsyncPsycopgDriver, SyncPsycopgDriver, is_dsn
from platina.drivers.psycopg.loop_end import close_with_loop, is_over
from platina.drivers.shield import shielded
from platina.outbox import Waiting, keep_up
from platina.runners import drive_async, drive_sync, held_async, held_sync, real_sources
from platina.sql.dialects.postgresql.compiler import PostgresCompiler
from platina.sql.dialects.postgresql.ddl import constraints


class _Sealed(NamedTuple):
    registry: SealedRegistry
    compiler: PostgresCompiler
    constraints: Constraints


class _Run(NamedTuple):
    """What a runner takes."""

    engine: Generator[Command, Reply, RunResult]
    usecase: str
    constraints: Constraints
    budget: timedelta | None
    journal: Journal


_LONGEST_KEY: Final = 255
_POOL: Final = Pool()
_DEFAULTS: Final = TxDefaults()

SEAL_WAIT = 60.0
"""Seconds. Two threads can wait for each other for ever: one seals and wants to import a module that
the other is importing, and that module calls ``seal()``."""


class App:
    """An application: where its database is, which modules declare it, how its runs behave.

    Building one does nothing: ``seal()`` imports and checks the modules, at startup, and the
    first run opens the connections. ``async with app:`` or ``with app:`` closes them at the end,
    as ``aclose()`` and ``close()`` do.
    """

    def __init__(
        self,
        *,
        dsn: str,
        modules: list[str] | tuple[str, ...],
        pool: Pool = _POOL,
        defaults: TxDefaults = _DEFAULTS,
        plugins: Sequence[Plugin] = (),
    ) -> None:
        self._modules: Final = _module_names(modules)
        if not is_dsn(dsn):  # what was given may hold a password, so no message repeats it
            raise UsageError(
                "App(dsn=...) is not a PostgreSQL connection string",
                hint='`dsn="postgresql://user:password@host/database"`, or `"host=... dbname=..."`',
            ) from None
        self._defaults: Final = _instance("defaults", defaults, TxDefaults)
        self._observers: Final = _observers(plugins)
        self._connections: Final = self._connect(dsn, _instance("pool", pool, Pool))
        self._sealing: Final = threading.Lock()
        self._sealer: int | None = None
        self._importing = ""
        self._sealed: _Sealed | None = None

    @property
    def modules(self) -> tuple[str, ...]:
        """The modules and packages the app was given."""
        return self._modules

    def seal(self) -> SealedRegistry:
        """Import the modules and check every declaration; ``SealError`` at the first mistake.
        No connection is made. A second call returns the same registry."""
        if self._sealer == threading.get_ident():
            raise SealError(
                "`app.seal()` was called by a module that it was importing",
                details=(("Module", self._importing),),
                hint="call it in the program that starts the app, or list the app's modules so that "
                "this one is not among them",
            )
        if not self._sealing.acquire(timeout=SEAL_WAIT):
            raise SealError(
                f"another thread has been in `app.seal()` for {SEAL_WAIT:g} seconds",
                details=(("Module", self._importing),),
                hint="this thread may be importing that module, or one it waits for: call "
                "`app.seal()` in the program that starts the app, not in a module. If the import "
                "is only slow, call it again",
            )
        try:
            if self._sealed is None:
                self._sealer = threading.get_ident()
                try:
                    registry = seal_modules(self._modules, self._imports)
                finally:
                    self._sealer = None
                entities = registry.entities
                self._sealed = _Sealed(registry, PostgresCompiler(entities), constraints(entities))
            return self._sealed.registry
        finally:
            self._sealing.release()

    def _imports(self, module: str) -> None:
        self._importing = module

    async def run(
        self,
        bound: Bound,
        /,
        *,
        idempotency_key: str | None = None,
        timeout: str | None = None,  # noqa: ASYNC109
    ) -> RunResult:
        """Run a use case in one transaction and return once it has committed. A second run with
        the same ``idempotency_key`` changes nothing and gets the result of the first.
        ``timeout`` replaces the use case's own budget for this run."""
        engine, usecase, known, budget, journal = self._prepared(bound, idempotency_key, timeout)
        with observed(self._observers, usecase, journal):
            source = await self._connections.for_async()
            return await drive_async(
                engine, source, usecase=usecase, constraints=known, budget=budget
            )

    def run_sync(
        self, bound: Bound, /, *, idempotency_key: str | None = None, timeout: str | None = None
    ) -> RunResult:
        """:meth:`run` for a caller without an event loop."""
        engine, usecase, known, budget, journal = self._prepared(bound, idempotency_key, timeout)
        with observed(self._observers, usecase, journal):
            source = self._connections.for_sync()
            return drive_sync(engine, source, usecase=usecase, constraints=known, budget=budget)

    async def query[R](
        self,
        query: Query[R],
        /,
        *,
        timeout: str | None = None,  # noqa: ASYNC109
    ) -> list[R]:
        """The rows of a query, in a transaction of its own that cannot write (READ COMMITTED).
        ``timeout`` replaces the app's own budget for this query."""
        engine, name, budget = self._reading(query, timeout)
        source = await self._connections.for_async()
        return cast("list[R]", await drive_async(engine, source, usecase=name, budget=budget))

    def query_sync[R](self, query: Query[R], /, *, timeout: str | None = None) -> list[R]:
        """:meth:`query` for a caller without an event loop."""
        engine, name, budget = self._reading(query, timeout)
        source = self._connections.for_sync()
        return cast("list[R]", drive_sync(engine, source, usecase=name, budget=budget))

    @asynccontextmanager
    async def read(
        self,
        *,
        consistency: Consistency,
        timeout: str | None = None,  # noqa: ASYNC109
    ) -> AsyncGenerator[Reader]:
        """Queries that all see one moment: ``async with app.read(consistency="snapshot") as r:``
        and ``await r.query(...)``. It holds a connection until the block ends, and ``timeout``
        is the budget of the whole block."""
        budget = query_budget(self._defaults, timeout)
        reads = Reads(self._ready("app.read").compiler, consistency, budget)
        async with held_async(await self._connections.for_async(), budget=budget) as held:
            try:
                yield Reader(held, reads)
            finally:
                reads.end()

    @contextmanager
    def read_sync(
        self, *, consistency: Consistency, timeout: str | None = None
    ) -> Generator[SyncReader]:
        """:meth:`read` for a caller without an event loop."""
        budget = query_budget(self._defaults, timeout)
        reads = Reads(self._ready("app.read").compiler, consistency, budget)
        with held_sync(self._connections.for_sync(), budget=budget) as held:
            try:
                yield SyncReader(held, reads)
            finally:
                reads.end()

    # ------------------------------------------------------------------- the consumers

    async def work(self, *, poll: str = "1s") -> None:
        """Keep the read models of ``mode="async"`` up to date, until the caller cancels:
        ``platina work`` is this in a process of its own. Each projection has one consumer, which
        looks for new events every ``poll``. One that meets an event it cannot apply stops there
        and says so in the log of ``platina``, while the others go on; when all have stopped,
        ``ConsumerStopped`` is raised. A second worker does no harm, and no work either: the one
        that is faster moves a consumer on."""
        every = duration(poll, "poll")
        consumers = self._consumers("app.work")
        source = await self._connections.for_async()
        await keep_up([partial(self._advance, source, one) for one in consumers], every)

    async def catch_up(self, *, timeout: str = "30s") -> None:  # noqa: ASYNC109
        """Apply every event that is committed, and return: for a test, or a scheduled job. An
        event waits for the transactions that began before its own, so another connection's open
        transaction may use up the ``timeout``."""
        waiting = Waiting(duration(timeout))
        consumers = self._consumers("app.catch_up")
        source = await self._connections.for_async()
        for one in consumers:
            ended = await self._advance(source, one)
            while not waiting.ends(one.name, ended):
                await anyio.sleep(waiting.pause(ended))
                ended = await self._advance(source, one)

    def catch_up_sync(self, *, timeout: str = "30s") -> None:
        """:meth:`catch_up` for a caller without an event loop."""
        waiting = Waiting(duration(timeout))
        consumers = self._consumers("app.catch_up")
        source = self._connections.for_sync()
        for one in consumers:
            ended = self._advance_sync(source, one)
            while not waiting.ends(one.name, ended):
                time.sleep(waiting.pause(ended))
                ended = self._advance_sync(source, one)

    async def _advance(self, source: AsyncSessionSource, consumer: ProjectionRecord) -> Pass:
        began = time.monotonic()
        engine, known = self._passing(consumer)
        ended = await drive_async(engine, source, usecase=consumer.name, constraints=known)
        report_pass(self._observers, consumer.name, time.monotonic() - began, ended)
        return ended

    def _advance_sync(self, source: SessionSource, consumer: ProjectionRecord) -> Pass:
        began = time.monotonic()
        engine, known = self._passing(consumer)
        ended = drive_sync(engine, source, usecase=consumer.name, constraints=known)
        report_pass(self._observers, consumer.name, time.monotonic() - began, ended)
        return ended

    def _passing(
        self, consumer: ProjectionRecord
    ) -> tuple[Generator[Command, Reply, Pass], Constraints]:
        registry, compiler, known = self._ready(consumer.name)
        return consume(consumer, registry.entities.event(consumer.event), compiler), known

    def _consumers(self, name: str) -> tuple[ProjectionRecord, ...]:
        found = self._ready(name).registry.projections.consumed
        if not found:
            raise UsageError(
                "the app has no async projection, so there is nothing to consume",
                usecase=name,
                hint='declare one with `@projection(..., mode="async")`',
            )
        return found

    def _reading(
        self, query: Query[Any], timeout: str | None
    ) -> tuple[Generator[Command, Reply, list[object]], str, timedelta | None]:
        compiler = self._ready("app.query").compiler
        ready = prepared(query, compiler)
        budget = query_budget(self._defaults, timeout)
        engine = run_query(ready, compiler, begin="statement", commit=True, budget=budget)
        return engine, ready.name, budget

    def _ready(self, name: str) -> _Sealed:
        if self._sealed is None:
            raise UsageError(
                "the app is not sealed", usecase=name, hint="call `app.seal()` once, at startup"
            )
        return self._sealed

    def _prepared(self, bound: Bound, key: str | None, timeout: str | None) -> _Run:
        name = _usecase_of(bound)
        registry, compiler, known = self._ready(name)
        record = registry.usecases.get(name)
        if record is None:
            raise UsageError(
                f"{name} is not a use case of this app",
                usecase=name,
                hint="list its module, or a package above it, in `App(modules=[...])`",
            )
        settings = settings_of(self._defaults, record.options, timeout)
        journal: Journal = []
        engine = run_usecase(
            record,
            bound_arguments(bound),
            RunId(str(uuid7())) if key is None else RunId(_checked(key, name), "caller"),
            settings,
            self._sources(),
            registry.entities,
            compiler,
            projections=registry.projections.inline,
            journal=journal,
        )
        return _Run(engine, name, known, settings.budget, journal)

    def _connect(self, dsn: str, pool: Pool) -> Connections:
        return _Pools(dsn, pool)

    def _sources(self) -> Sources:
        """Where a run gets its IDs and its time; the test kit replaces the clock."""
        return real_sources()

    # ------------------------------------------------------------------- the connections

    def close(self) -> None:
        """Close the connections of ``run_sync``."""
        self._connections.close()

    async def aclose(self) -> None:
        """Close the connections of ``run`` and of ``run_sync``."""
        await self._connections.aclose()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()


class Connections(Protocol):
    """Where the runs of an app get their sessions."""

    def for_sync(self) -> SessionSource: ...

    async def for_async(self) -> AsyncSessionSource: ...

    def close(self) -> None: ...

    async def aclose(self) -> None: ...


class _Opened(NamedTuple):
    """The async pool of one event loop."""

    loop: EventLoopToken
    driver: AsyncPsycopgDriver
    ready: anyio.Event
    """Set when it was opened, or could not be."""


class _Pools:
    """The two pools, each opened by its first run. Opening does not wait for a connection: the
    run does, within its own budget. The async one serves one event loop at a time, and is closed when
    that ends. A process that was forked has none: it shares the sockets of the one that opened them,
    so it leaves those alone and opens its own."""

    def __init__(self, dsn: str, pool: Pool) -> None:
        self._dsn = dsn
        self._pool = pool
        self._lock = threading.Lock()
        self._sync: SyncPsycopgDriver | None = None
        self._async: _Opened | None = None
        self._call_off: Callable[[], None] | None = None
        if hasattr(os, "register_at_fork"):  # not on Windows, which has no fork either
            os.register_at_fork(after_in_child=partial(_leave_to_the_parent, weakref.ref(self)))

    def leave_to_the_parent(self) -> None:
        """In a forked process: forget what the parent opened. psycopg closes no connection of
        another process. The lock is another one, since a thread that is not here may have held it."""
        self._lock = threading.Lock()
        self._sync = self._async = self._call_off = None

    def for_sync(self) -> SyncPsycopgDriver:
        with self._lock:
            if self._sync is None:
                driver = SyncPsycopgDriver(
                    self._dsn, min_size=self._pool.min_size, max_size=self._pool.max_size
                )
                driver.start()
                self._sync = driver
            return self._sync

    async def for_async(self) -> AsyncPsycopgDriver:
        while True:
            held, first = self._held()
            if first:
                return await self._opened(held)
            await held.ready.wait()
            if self._async is held:
                return held.driver

    def _held(self) -> tuple[_Opened, bool]:
        """The pool of the running loop, and whether the caller has to open it. Nothing waits here for
        another loop: a lock of ``anyio`` that two loops want would never wake the second."""
        loop = current_token()
        with self._lock:
            held = self._async
            if held is not None and not is_over(held.loop):
                self._require(held, loop)
                return held, False
            driver = AsyncPsycopgDriver(
                self._dsn, min_size=self._pool.min_size, max_size=self._pool.max_size
            )
            self._async = held = _Opened(loop, driver, anyio.Event())
            return held, True

    async def _opened(self, held: _Opened) -> AsyncPsycopgDriver:
        try:
            await held.driver.start()
            self._call_off = close_with_loop(held.driver, partial(self._forget, held))
        except BaseException:
            self._forget(held)
            raise
        finally:
            held.ready.set()
        return held.driver

    def _forget(self, held: _Opened) -> None:
        with self._lock:
            if self._async is held:
                self._async = self._call_off = None

    @staticmethod
    def _require(held: _Opened, loop: EventLoopToken) -> None:
        if held.loop != loop:
            raise UsageError(
                "the app's connections belong to another event loop",
                hint="build one App for each loop that runs at the same time",
            )

    def close(self) -> None:
        with self._lock:
            driver, self._sync = self._sync, None
        if driver is not None:
            driver.close()

    async def aclose(self) -> None:
        held = self._async
        over = held is not None and is_over(held.loop)
        if held is not None and not over:
            self._require(held, current_token())  # a refused call closes nothing
        try:
            if held is not None and over:
                self._forget(held)
            elif held is not None:
                if self._call_off is not None:
                    self._call_off()
                self._forget(held)
                await held.driver.close()
        finally:
            # In a thread, since it waits for the pool's; one that no other work can occupy.
            with shielded():  # a cancelled block closes its app too
                await anyio.to_thread.run_sync(self.close, limiter=anyio.CapacityLimiter(1))


def _leave_to_the_parent(pools: weakref.ref[_Pools]) -> None:
    found = pools()
    if found is not None:
        found.leave_to_the_parent()


def _instance[T](name: str, given: object, cls: type[T]) -> T:
    if not isinstance(given, cls):
        raise UsageError(
            f"App({name}=...) is not a {cls.__qualname__}", hint=f"`{name}={cls.__qualname__}(...)`"
        )
    return given


def _module_names(given: object) -> tuple[str, ...]:
    names = tuple(cast("Sequence[object]", given)) if isinstance(given, (list, tuple)) else ()
    found = tuple(name for name in names if isinstance(name, str))
    if not found or len(found) < len(names):
        raise UsageError(
            "App(modules=...) is not a list of module names",
            hint='`modules=["shop.billing", "shop.catalog"]`: packages or modules',
        )
    return found


def _observers(given: Sequence[Plugin]) -> tuple[Plugin, ...]:
    if not isinstance(given, Sequence):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise UsageError("App(plugins=...) is not a list", hint="`plugins=[TracingPlugin()]`")
    for one in given:
        methods = [getattr(one, name, None) for name in ("run_ended", "consumed")]
        told = [method for method in methods if callable(method)]
        if not told or isinstance(one, type) or any(map(_waits, told)):
            raise UsageError(
                f"App(plugins=...) lists {type(one).__qualname__}, which is not an Observer",
                hint="give an object with a method `run_ended(self, report: RunReport) -> None` or "
                "`consumed(self, report: ConsumerReport) -> None`, which is not `async`",
            )
    return tuple(given)


def _waits(method: object) -> bool:
    called = getattr(type(method), "__call__", None)  # noqa: B004 - of an object as a method
    return iscoroutinefunction(method) or iscoroutinefunction(called)


def _checked(key: object, usecase: str) -> str:
    """A key PostgreSQL can hold in an index, which one that a client chose need not be."""
    if isinstance(key, str) and 0 < len(key) <= _LONGEST_KEY and key.isprintable():
        return key
    raise UsageError(
        f"the idempotency key is not a text of 1 to {_LONGEST_KEY} printable characters",
        usecase=usecase,
        hint="pass what the client sent to name its request, such as a UUID as text",
    )


def _usecase_of(given: object) -> str:
    if not isinstance(given, Bound):
        raise UsageError(
            f"app.run was given {type(given).__qualname__}, not a bound use case",
            hint="`app.run(pay.bind(order=Order.ref(order_id)))`",
        )
    return bound_usecase(given)
