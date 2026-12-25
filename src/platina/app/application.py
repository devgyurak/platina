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
from platina.app.jobs import Runs, Worker
from platina.app.observe import Plugin, observed, report_pass, report_take
from platina.app.reading import Consistency, Reader, Reads, SyncReader, prepared
from platina.app.registry import SealedRegistry, seal_modules
from platina.app.services import Factory, Services, opened
from platina.core.changes.bound import Bound, bound_arguments, bound_usecase
from platina.core.engine.commands import Command, Reply
from platina.core.engine.consume import consume
from platina.core.engine.dialect import Job
from platina.core.engine.jobs import Ended, Taken, settle
from platina.core.engine.journal import Journal
from platina.core.engine.passes import Pass
from platina.core.engine.reading import run_query
from platina.core.engine.result import RunResult
from platina.core.engine.run import RunId, Sources, run_usecase
from platina.core.errors import SealError, UsageError
from platina.core.model.queries import Query
from platina.core.plan.options import duration
from platina.core.plan.processes import ProcessRecord
from platina.core.plan.projections import ProjectionRecord
from platina.drivers.errors import Constraints
from platina.drivers.interface import AsyncSessionSource, SessionSource
from platina.drivers.psycopg import AsyncPsycopgDriver, SyncPsycopgDriver, is_dsn
from platina.drivers.psycopg.loop_end import close_with_loop, is_over
from platina.drivers.shield import shielded
from platina.outbox import Jobs, Lane, Waiting, follow, keep_up, work_off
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
_THEN: Final = (None,)
"""The lane of the use cases, beside those of the handlers."""
_TOLD: Final = ("run_ended", "consumed", "job_ended")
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
        self._factories: Final[dict[type[Any], Factory[Any]]] = {}

    def provide[T](self, cls: type[T], factory: Factory[T], /) -> None:
        """Say how to make the object that the ``@process`` handlers with a parameter of the class
        ``cls`` get: ``app.provide(PgClient, lambda: PgClient(url))``. A worker makes one when it
        starts and gives it to every call. When ``factory`` returns an async context manager, the
        worker enters it, and leaves it at the end. A second call for a class replaces the first,
        as a test does with a fake.

        mypy refuses a ``Protocol`` or an abstract class for ``cls`` until its error code
        ``type-abstract`` is disabled; a base class that is not abstract needs nothing."""
        if not isinstance(cls, type) or not callable(factory):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise UsageError(
                "app.provide(...) takes a class and a function that makes an object of it",
                hint="`app.provide(PgClient, lambda: PgClient(url))`",
            )
        self._factories[cls] = factory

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
        return await self._run(self._prepared(bound, _run_id(idempotency_key, bound), timeout))

    async def _run(self, prepared: _Run) -> RunResult:
        engine, usecase, known, budget, journal = prepared
        with observed(self._observers, usecase, journal):
            source = await self._connections.for_async()
            return await drive_async(
                engine, source, usecase=usecase, constraints=known, budget=budget
            )

    def run_sync(
        self, bound: Bound, /, *, idempotency_key: str | None = None, timeout: str | None = None
    ) -> RunResult:
        """:meth:`run` for a caller without an event loop."""
        return self._run_sync(self._prepared(bound, _run_id(idempotency_key, bound), timeout))

    def _run_sync(self, prepared: _Run) -> RunResult:
        engine, usecase, known, budget, journal = prepared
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

    # ------------------------------------------------------------------- the worker

    async def work(self, *, poll: str = "1s", jobs: int = 10) -> None:
        """Do what is left to do after the commits, until the caller cancels: ``platina work`` is
        this in a process of its own. It keeps the read models of ``mode="async"`` up to date,
        calls the ``@process`` handlers and runs the use cases of ``then``. Each projection and each
        handler looks for new events every ``poll``, and each handler, as all the use cases together,
        has up to ``jobs`` jobs at a time.

        A projection that meets an event it cannot apply stops there and says so in the log of
        ``platina``, while the others go on; when all have stopped, ``ConsumerStopped`` is raised.
        Any number of workers may run: a job is one worker's at a time, and a consumer is moved on
        by the one that is faster."""
        every, slots = duration(poll, "poll"), _slots(jobs)
        sealed = self._ready_to_work("app.work")
        async with self._worker(sealed) as worker:
            source = await self._connections.for_async()
            lanes: list[Lane] = [
                partial(follow, partial(self._advance, source, one), every)
                for one in sealed.registry.projections.consumed
            ]
            for one in (*sealed.registry.processes, *_THEN[: bool(sealed.registry.usecases)]):
                lane = Jobs(
                    None if one is None else partial(self._hand_out, source, worker, one),
                    partial(self._take, source, worker, one),
                    partial(worker.do, source),
                )
                lanes.append(partial(work_off, lane, slots, every))
            await keep_up(lanes)

    async def catch_up(self, *, timeout: str = "30s") -> None:  # noqa: ASYNC109
        """Do everything that is left to do after the commits, and return: for a test, or a
        scheduled job. The read models get every event that is committed, and the jobs that are
        due are done one by one, with those that they lead to. When one failed, its error is
        raised after the others were done; a job that waits to be tried again is left.

        An event waits for the transactions that began before its own, so another connection's
        open transaction may use up the ``timeout``."""
        waiting = Waiting(duration(timeout))
        sealed = self._ready_to_work("app.catch_up")
        failed: list[Exception] = []
        async with self._worker(sealed) as worker:
            source = await self._connections.for_async()
            busy = True
            while busy:
                for one in sealed.registry.projections.consumed:
                    ended = await self._advance(source, one)
                    while not waiting.ends(f"the projection {one.name}", ended):
                        await anyio.sleep(waiting.pause(ended))
                        ended = await self._advance(source, one)
                for handler in sealed.registry.processes:
                    ended = await self._hand_out(source, worker, handler)
                    while not waiting.ends(f"the handler {handler.name}", ended):
                        await anyio.sleep(waiting.pause(ended))
                        ended = await self._hand_out(source, worker, handler)
                busy = False
                for lane in (*sealed.registry.processes, *_THEN):
                    while (taken := _held(await self._take(source, worker, lane, 1))) is not None:
                        for job in taken:
                            if waiting.over:
                                await worker.give_back(source, job)
                                waiting.require("the jobs were not done")
                            busy = True
                            failed += _failure(await worker.do(source, job))
        if failed:
            raise failed[0]

    def catch_up_sync(self, *, timeout: str = "30s") -> None:
        """:meth:`catch_up` for a caller without an event loop, in an app without ``@process``
        handlers, which need one."""
        waiting = Waiting(duration(timeout))
        sealed = self._ready_to_work("app.catch_up")
        if sealed.registry.processes:
            raise UsageError(
                "the app has @process handlers, which need an event loop",
                usecase="app.catch_up",
                hint="`await app.catch_up()`, or `anyio.run(app.catch_up)`",
            )
        source = self._connections.for_sync()
        worker = self._working(sealed, {})
        failed: list[Exception] = []
        busy = True
        while busy:
            for one in sealed.registry.projections.consumed:
                ended = self._advance_sync(source, one)
                while not waiting.ends(f"the projection {one.name}", ended):
                    time.sleep(waiting.pause(ended))
                    ended = self._advance_sync(source, one)
            busy = False
            while (jobs := _held(self._take_sync(source, worker))) is not None:
                for job in jobs:
                    if waiting.over:
                        drive_sync(settle(job, None, sealed.compiler), source, usecase=job.handler)
                        waiting.require("the jobs were not done")
                    busy = True
                    failed += _failure(worker.do_sync(source, job))
        if failed:
            raise failed[0]

    def _ready_to_work(self, name: str) -> _Sealed:
        sealed = self._ready(name)
        registry = sealed.registry
        if not (registry.projections.consumed or registry.processes or registry.usecases):
            raise UsageError(
                "the app has no use case, no async projection and no @process handler, so there "
                "is nothing to do",
                usecase=name,
            )
        return sealed

    @asynccontextmanager
    async def _worker(self, sealed: _Sealed) -> AsyncGenerator[Worker]:
        async with opened(self._factories, sealed.registry.processes) as services:
            yield self._working(sealed, services)

    def _working(self, sealed: _Sealed, services: Services) -> Worker:
        registry = sealed.registry

        async def run(bound: Bound, run_id: RunId) -> RunResult:
            return await self._run(self._prepared(bound, run_id))

        def run_sync(bound: Bound, run_id: RunId) -> RunResult:
            return self._run_sync(self._prepared(bound, run_id))

        return Worker(
            sealed.compiler,
            registry.usecases,
            {one.name: one for one in registry.processes},
            {info.name: info for info in registry.entities.events},
            Runs(run, run_sync),
            services,
            self._sources().jitter,
            query_budget(self._defaults, None),
            self._observers,
        )

    async def _hand_out(
        self, source: AsyncSessionSource, worker: Worker, handler: ProcessRecord
    ) -> Pass:
        began = time.monotonic()
        ended = await drive_async(worker.reading(handler), source, usecase=handler.name)
        report_pass(self._observers, handler.name, time.monotonic() - began, ended)
        return ended

    async def _take(
        self,
        source: AsyncSessionSource,
        worker: Worker,
        handler: ProcessRecord | None,
        limit: int,
    ) -> Taken:
        name = "then" if handler is None else handler.name
        began = time.monotonic()
        taken = await drive_async(worker.taking(handler, limit), source, usecase=name)
        report_take(self._observers, name, time.monotonic() - began, taken)
        return taken

    def _take_sync(self, source: SessionSource, worker: Worker) -> Taken:
        began = time.monotonic()
        taken = drive_sync(worker.taking(None, 1), source, usecase="then")
        report_take(self._observers, "then", time.monotonic() - began, taken)
        return taken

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

    def _prepared(self, bound: Bound, run_id: RunId, timeout: str | None = None) -> _Run:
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
            run_id,
            settings,
            self._sources(),
            registry.entities,
            compiler,
            projections=registry.projections.inline,
            usecases=registry.usecases,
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
        methods = [getattr(one, name, None) for name in _TOLD]
        told = [method for method in methods if callable(method)]
        if not told or isinstance(one, type) or any(map(_waits, told)):
            raise UsageError(
                f"App(plugins=...) lists {type(one).__qualname__}, which is not an Observer",
                hint="give an object with a method `run_ended(self, report: RunReport) -> None`, "
                "`consumed(self, report: ConsumerReport) -> None` or "
                "`job_ended(self, report: JobReport) -> None`, which is not `async`",
            )
    return tuple(given)


def _waits(method: object) -> bool:
    called = getattr(type(method), "__call__", None)  # noqa: B004 - of an object as a method
    return iscoroutinefunction(method) or iscoroutinefunction(called)


def _slots(jobs: object) -> int:
    if type(jobs) is int and jobs > 0:
        return jobs
    raise UsageError(f"jobs={jobs!r} is not a number of jobs", hint="`app.work(jobs=10)`")


def _held(taken: Taken) -> tuple[Job, ...] | None:
    """The jobs, or ``None`` when there is nothing to do now."""
    if taken.error is not None:
        raise taken.error
    return taken.jobs if taken.jobs or taken.more else None


def _failure(ended: Ended) -> list[Exception]:
    return [] if ended.error is None else [ended.error]


def _run_id(key: str | None, bound: Bound) -> RunId:
    if key is None:
        return RunId(str(uuid7()))
    return RunId(_checked(key, _usecase_of(bound)), "caller")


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
