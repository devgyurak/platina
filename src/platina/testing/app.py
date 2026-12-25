"""``TestApp``: an application on a test's own database, and what a test asks of its runs."""

import inspect
from collections.abc import AsyncGenerator, Awaitable, Generator, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import ClassVar, Protocol, TypeIs, override

import anyio

from platina.app import App, Pool, RunReport
from platina.core.engine.run import Sources
from platina.core.errors import UsageError
from platina.core.model.functions import registry_name
from platina.core.model.usecases import Usecase
from platina.drivers.interface import AsyncSession, Reply, Session, Statement
from platina.drivers.psycopg import AsyncPsycopgDriver, SyncPsycopgDriver
from platina.drivers.shield import shielded

type RoundTrip = tuple[str, ...]
"""The statements that were sent together."""


class Meeting(Protocol):
    """Where ``run_sync`` waits, for ``pause_after_load``: a ``threading.Barrier`` or ``Event``."""

    def wait(self, timeout: float, /) -> object: ...


class AsyncMeeting(Protocol):
    """Where ``run`` waits, for ``pause_after_load``: an ``asyncio.Barrier``, an ``anyio.Event``."""

    def wait(self) -> Awaitable[object]: ...


@dataclass(frozen=True, slots=True, eq=False)
class _Block:
    """What a ``with`` block of a test asks of the runs of ``app`` inside it."""

    app: TestApp
    now: datetime | None = None
    sent: list[RoundTrip] | None = None
    pause: tuple[Meeting | AsyncMeeting, float] | None = None


_BLOCKS: ContextVar[tuple[_Block, ...]] = ContextVar("platina_test_blocks", default=())
"""The open blocks, outer first. A task that a block starts is inside it; a thread is
not, except on a free-threaded Python, where a new thread inherits the context by default."""


class TestApp(App):
    """``app`` on another database: what it declares, with its defaults and its observers.

    Every run and query has a connection of its own, closed when it ends. So nothing is left open
    after a test, any number of runs can wait for each other, and one object serves several event
    loops. How the app behaves when its pool is empty is not tested with it.
    """

    __test__: ClassVar[bool] = False  # its name starts with Test, and pytest collects classes

    def __init__(self, app: App, dsn: str, /) -> None:
        self.stats = Stats()
        observers = (*app._observers, self.stats)
        super().__init__(dsn=dsn, modules=app.modules, defaults=app._defaults, plugins=observers)
        app.seal()
        self._sealed = app._sealed
        self._factories.update(app._factories)

    @override
    def _connect(self, dsn: str, pool: Pool) -> _PerSession:
        return _PerSession(self, dsn)

    @contextmanager
    def freeze_now(self, at: datetime, /) -> Generator[None]:
        """Every ``Now`` of the runs in the block is ``at``, also when an attempt is repeated. The
        clock of the database, as in ``server_now()``, goes on. A thread opens its own block:
        only a free-threaded Python starts it inside this one."""
        if not isinstance(at, datetime) or at.utcoffset() is None:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise UsageError(
                f"freeze_now(...) takes an aware datetime, not {at!r}",
                hint="`datetime(2026, 12, 1, tzinfo=UTC)`",
            )
        with _opened(_Block(self, now=at.astimezone(UTC))):
            yield

    @contextmanager
    def expect_roundtrips(self, *, max: int) -> Generator[list[RoundTrip]]:
        """Fail with an ``AssertionError`` when the runs and queries of the block needed more than
        ``max`` round trips, repeated attempts included. The block gets the list of them. What
        another thread runs does not count, except on a free-threaded Python, where a thread
        started in the block is inside it: elsewhere it opens its own block."""
        sent: list[RoundTrip] = []
        with _opened(_Block(self, sent=sent)):
            yield sent
        if len(sent) > max:
            trips = "\n".join(f"  {number}. {'; '.join(one)}" for number, one in enumerate(sent, 1))
            raise AssertionError(f"{len(sent)} round trips, and at most {max} expected:\n{trips}")

    @contextmanager
    def pause_after_load(
        self, meeting: Meeting | AsyncMeeting, /, *, timeout: float = 10
    ) -> Generator[None]:
        """Each run of the block waits at ``meeting`` once, when it has loaded its rows and before
        it writes, so that a test decides what happens between the two. A repeated attempt does
        not wait. ``run`` takes an ``asyncio.Barrier`` or an ``anyio.Event``, ``run_sync`` a
        ``threading`` one; a run that waits longer than ``timeout`` seconds fails."""
        with _opened(_Block(self, pause=(meeting, timeout))):
            yield

    @override
    def _sources(self) -> Sources:
        sources = super()._sources()
        frozen = [block.now for block in _open_for(self) if block.now is not None]
        return replace(sources, clock=lambda: frozen[-1]) if frozen else sources


class Stats:
    """The runs of a :class:`TestApp` that have ended."""

    def __init__(self) -> None:
        self.reports: list[RunReport] = []

    def run_ended(self, report: RunReport, /) -> None:
        self.reports.append(report)

    def retries(self, usecase: Usecase[...], /) -> int:
        """How many attempts the runs of ``usecase`` had to repeat."""
        name = registry_name(usecase.__platina_function__)
        return sum(max(0, len(one.attempts) - 1) for one in self.reports if one.usecase == name)

    def serialization_failures(self) -> int:
        """How many transactions PostgreSQL gave up for a conflict (40001) or a deadlock
        (40P01)."""
        attempts = [attempt for report in self.reports for attempt in report.attempts]
        return sum(attempt.outcome == "conflict" for attempt in attempts)


@contextmanager
def _opened(block: _Block) -> Generator[None]:
    token = _BLOCKS.set((*_BLOCKS.get(), block))
    try:
        yield
    finally:
        _BLOCKS.reset(token)


def _open_for(app: TestApp) -> tuple[_Block, ...]:
    return tuple(block for block in _BLOCKS.get() if block.app is app)


def _is_async(meeting: Meeting | AsyncMeeting) -> TypeIs[AsyncMeeting]:
    return inspect.iscoroutinefunction(meeting.wait)


def _wrong_meeting(meeting: object, method: str, example: str) -> UsageError:
    return UsageError(
        f"{method} cannot wait at a {type(meeting).__qualname__}", hint=f"pass {example}"
    )


def _met(came: object, timeout: float) -> None:
    """``Event.wait`` says ``False`` when the time was over; a ``Barrier`` gives a number, which
    may be 0, or raises."""
    if came is False:
        raise AssertionError(
            f"a run waited {timeout} s after its load, and the test did not let it go on"
        )


# --------------------------------------------------------------------------- the connections


class _PerSession:
    """The connections of a test app."""

    def __init__(self, app: TestApp, dsn: str) -> None:
        self._app = app
        self._dsn = dsn

    def for_sync(self) -> _SyncSource:
        return _SyncSource(self._dsn, _Watch(_open_for(self._app)))

    async def for_async(self) -> _AsyncSource:
        return _AsyncSource(self._dsn, _Watch(_open_for(self._app)))

    def close(self) -> None:
        """Nothing is open between runs."""

    async def aclose(self) -> None:
        """Nothing is open between runs."""


class _Watch:
    """What one run or query sends, for the blocks around it."""

    def __init__(self, blocks: tuple[_Block, ...]) -> None:
        self._sent = [block.sent for block in blocks if block.sent is not None]
        self._pauses = [block.pause for block in blocks if block.pause is not None]
        self._claimed = False

    def pauses(self, statements: Sequence[Statement]) -> list[tuple[Meeting | AsyncMeeting, float]]:
        """Where to wait before ``statements`` are sent: a run ends its first attempt."""
        first = statements[0].sql if statements else ""
        ends = first == "ROLLBACK" or any(one.sql == "COMMIT" for one in statements)
        found: list[tuple[Meeting | AsyncMeeting, float]] = []
        if self._claimed and ends:
            found, self._pauses = self._pauses, []
        self._claimed = self._claimed or any("run_claim" in one.sql for one in statements)
        return found

    def sends(self, statements: Sequence[Statement]) -> None:
        for sent in self._sent:
            sent.append(tuple(one.sql for one in statements))


class _SyncSource:
    def __init__(self, dsn: str, watch: _Watch) -> None:
        self._dsn = dsn
        self._watch = watch

    @contextmanager
    def session(self, max_wait: float | None = None, /) -> Generator[Session]:
        with SyncPsycopgDriver(self._dsn) as driver, driver.session(max_wait) as session:
            yield _SyncWatched(session, self._watch)


class _SyncWatched:
    def __init__(self, session: Session, watch: _Watch) -> None:
        self._session = session
        self._watch = watch

    def pipeline(self, statements: Sequence[Statement], /) -> Reply:
        for meeting, timeout in self._watch.pauses(statements):
            if _is_async(meeting):
                raise _wrong_meeting(meeting, "run_sync", "`threading.Barrier(2)`")
            _met(meeting.wait(timeout), timeout)
        self._watch.sends(statements)
        return self._session.pipeline(statements)

    def copy_in(self, statement: Statement, rows: Sequence[Sequence[object]], /) -> Reply:
        self._watch.sends([statement])
        return self._session.copy_in(statement, rows)


class _AsyncSource:
    def __init__(self, dsn: str, watch: _Watch) -> None:
        self._dsn = dsn
        self._watch = watch

    @asynccontextmanager
    async def session(self, max_wait: float | None = None, /) -> AsyncGenerator[AsyncSession]:
        driver = AsyncPsycopgDriver(self._dsn)
        await driver.start()
        try:
            async with driver.session(max_wait) as session:
                yield _AsyncWatched(session, self._watch)
        finally:
            with shielded():
                await driver.close()


class _AsyncWatched:
    def __init__(self, session: AsyncSession, watch: _Watch) -> None:
        self._session = session
        self._watch = watch

    async def pipeline(self, statements: Sequence[Statement], /) -> Reply:
        for meeting, timeout in self._watch.pauses(statements):
            if not _is_async(meeting):
                raise _wrong_meeting(meeting, "run", "`asyncio.Barrier(2)`")
            with anyio.move_on_after(timeout) as waiting:
                await meeting.wait()
            _met(not waiting.cancelled_caught, timeout)
        self._watch.sends(statements)
        return await self._session.pipeline(statements)

    async def copy_in(self, statement: Statement, rows: Sequence[Sequence[object]], /) -> Reply:
        self._watch.sends([statement])
        return await self._session.copy_in(statement, rows)
