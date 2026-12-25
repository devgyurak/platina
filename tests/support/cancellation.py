"""Cancelling async driver work while it is under way, without timing.

``cancel_driver_open`` cancels ``AsyncPsycopgDriver.__aenter__`` while the pool's first
connection attempt is in flight: the "server" is a local socket that accepts and never answers,
so its ``accept()`` returning is the observable proof that the pool has started connecting.

``cancel_pipeline_waiting_on_lock`` makes the server block deterministically: a plain connection
holds ``pg_advisory_lock(1)`` and the session's pipeline asks for the same lock. The helper
waits until ``pg_locks`` shows the session's backend waiting - polling over a second async
connection, each poll an await on the event loop - and only then cancels the task. Every wait is
bounded (``asyncio.timeout``), so a driver that swallows the cancellation or hangs while
releasing makes the scenario report a ``TimeoutError`` instead of hanging the test run.
"""

from __future__ import annotations

import asyncio
import socket
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Final, Literal, LiteralString

import anyio
import psycopg
from psycopg.rows import TupleRow

from platina.drivers.interface import AsyncSession, Reply, SessionUnavailable
from platina.drivers.psycopg import AsyncPsycopgDriver
from platina.drivers.psycopg._interrupt import InterruptibleConnection, interruptible
from platina.drivers.psycopg.loop_end import close_with_loop
from tests.support.drivers import collecting_nothing
from tests.support.network import Network, network_to
from tests.support.statements import BACKEND_PID, SQL, first_value

_BOUND: Final = 10.0  # seconds; a bound against hanging, never a timing assertion
_TAKE_LOCK: Final = SQL("SELECT pg_advisory_lock(1)")
WAIT_FOR_THE_LOCK: Final = "SELECT pg_advisory_lock(1)"
_WAITING: Final = "SELECT count(*) FROM pg_locks WHERE NOT granted AND pid = %s"
_IDLE_IN_TRANSACTION: Final = (
    "SELECT count(*) FROM pg_stat_activity WHERE state = 'idle in transaction' AND pid = %s"
)


@dataclass(frozen=True, slots=True)
class CancelledPipeline:
    """What happened: the cancelled task's ``outcome`` (its exception, or the reply it returned
    instead), the backend pids of the cancelled session and of the next session, and the reply
    to ``SELECT 1`` in the next session.
    """

    outcome: BaseException | Reply
    cancelled_pid: int
    next_pid: int
    next_reply: Reply


type How = Literal["task", "scope"]
"""``task.cancel()``, once; or an anyio scope, which cancels every ``await`` inside it."""


def cancel_pipeline_waiting_on_lock(dsn: str, how: How) -> CancelledPipeline:
    """Cancel a pipeline blocked on an advisory lock; then open the next session."""
    with psycopg.connect(dsn, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(1)")
        return asyncio.run(_scenario(dsn, how, _take_lock, _until_waiting))


def cancel_copy_waiting_on_lock(dsn: str, how: How) -> CancelledPipeline:
    """The same with a COPY into the table ``items``, which is locked."""
    with psycopg.connect(dsn) as holder:
        holder.execute("LOCK TABLE items")
        return asyncio.run(_scenario(dsn, how, _copy_items, _until_waiting))


def cancel_while_computing(dsn: str, how: How) -> CancelledPipeline:
    """The same with a session that runs nothing, in an open transaction."""
    return asyncio.run(_scenario(dsn, how, _begin_and_compute, _until_in_transaction))


type _Work = Callable[[AsyncSession], Awaitable[Reply]]
type _Until = Callable[[psycopg.AsyncConnection[TupleRow], int], Awaitable[None]]


async def _scenario(dsn: str, how: How, work: _Work, until: _Until) -> CancelledPipeline:
    async with (
        AsyncPsycopgDriver(dsn, max_size=1, timeout=_BOUND) as driver,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as observer,
    ):
        started: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        scope = anyio.CancelScope()
        task = asyncio.create_task(_in_session(driver, started, scope, work))
        async with asyncio.timeout(_BOUND):
            cancelled_pid = await started
            await until(observer, cancelled_pid)
        _CANCEL[how](task, scope)
        outcome = await _outcome(task)
        async with asyncio.timeout(_BOUND), driver.session() as session:
            next_pid = await _pid(session)
            next_reply = await session.pipeline([SQL("SELECT 1")])
    return CancelledPipeline(outcome, cancelled_pid, next_pid, next_reply)


_CANCEL: Final[Mapping[How, Callable[[asyncio.Task[Reply], anyio.CancelScope], object]]] = {
    "task": lambda task, _: task.cancel(),
    "scope": lambda _, scope: scope.cancel(),
}


async def _take_lock(session: AsyncSession) -> Reply:
    return await session.pipeline([_TAKE_LOCK])


async def _copy_items(session: AsyncSession) -> Reply:
    return await session.copy_in(SQL("COPY items (id, qty) FROM STDIN"), [(2, 1)])


async def _begin_and_compute(session: AsyncSession) -> Reply:
    reply = await session.pipeline([SQL("BEGIN"), SQL("SELECT 1")])
    await anyio.sleep(60)
    return reply


async def _in_session(
    driver: AsyncPsycopgDriver,
    started: asyncio.Future[int],
    scope: anyio.CancelScope,
    work: _Work,
) -> Reply:
    with scope:
        async with driver.session() as session:
            started.set_result(await _pid(session))
            return await work(session)
    raise asyncio.CancelledError  # what ``scope`` caught


async def _until_waiting(observer: psycopg.AsyncConnection[TupleRow], pid: int) -> None:
    await _until(observer, _WAITING, pid)


async def _until_in_transaction(observer: psycopg.AsyncConnection[TupleRow], pid: int) -> None:
    await _until(observer, _IDLE_IN_TRANSACTION, pid)


async def _until(
    observer: psycopg.AsyncConnection[TupleRow], query: LiteralString, pid: int
) -> None:
    while True:
        cursor = await observer.execute(query, (pid,))
        row = await cursor.fetchone()
        if row is not None and row[0] > 0:
            return


async def _outcome(task: asyncio.Task[Reply]) -> BaseException | Reply:
    try:
        async with asyncio.timeout(_BOUND):
            return await task
    except (asyncio.CancelledError, TimeoutError) as error:
        return error


async def _pid(session: AsyncSession) -> int:
    pid = first_value(await session.pipeline([BACKEND_PID]))
    assert isinstance(pid, int)
    return pid


@dataclass(frozen=True, slots=True)
class CancelledOpen:
    """What awaiting the cancelled ``__aenter__`` raised (``None``: it returned) and what a
    ``session()`` on the same driver raised afterwards (``None``: it gave a session).
    """

    outcome: BaseException | None
    session_error: BaseException | None

    def session_error_cause(self) -> Exception | None:
        """The driver exception behind a ``SessionUnavailable`` from ``session()``."""
        assert isinstance(self.session_error, SessionUnavailable), repr(self.session_error)
        return self.session_error.fault.cause


def outlast_the_grace() -> BaseException | Reply:
    """A round trip whose own deadline passes, as it does when a cancelled one is not answered in
    time and anyio takes the cancellation for one of that deadline."""

    async def scenario() -> BaseException | Reply:
        conn = object.__new__(InterruptibleConnection)

        async def round_trip() -> Reply:
            scope = conn.round_trip
            assert scope is not None
            scope.deadline = anyio.current_time()
            await anyio.sleep(60)
            raise AssertionError("the deadline had passed")

        return await _outcome(asyncio.ensure_future(interruptible(conn, round_trip)))

    return asyncio.run(scenario())


def cancel_driver_open() -> CancelledOpen:
    """Cancel opening a driver (``min_size=1``) while its pool is connecting; try a session."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.setblocking(False)
        port: int = listener.getsockname()[1]
        conninfo = f"postgresql://platina:platina@127.0.0.1:{port}/platina?connect_timeout=5"
        return asyncio.run(_open_scenario(listener, conninfo))


def end_the_loop_while_connecting() -> bool:
    """Whether the server sees its end closed after the event loop ended during a connection attempt
    that it did not answer. No garbage is collected."""

    async def scenario() -> socket.socket:
        port: int = listener.getsockname()[1]
        driver = AsyncPsycopgDriver(f"postgresql://platina:platina@127.0.0.1:{port}/platina")
        await driver.start()
        close_with_loop(driver, lambda: None)
        async with asyncio.timeout(_BOUND):
            accepted, _ = await asyncio.get_running_loop().sock_accept(listener)
        return accepted

    with socket.create_server(("127.0.0.1", 0)) as listener, collecting_nothing():
        listener.setblocking(False)
        with asyncio.run(scenario()) as accepted:
            accepted.settimeout(_BOUND)
            return _ended(accepted)


def _ended(accepted: socket.socket) -> bool:
    try:
        while accepted.recv(4096):
            pass
    except TimeoutError:
        return False
    return True


def end_the_loop_while_configuring(dsn: str) -> None:
    """The event loop ends while a new connection of the pool waits for its settings, which a test
    has replaced by ``WAIT_FOR_THE_LOCK``."""

    async def scenario() -> None:
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as other:
            await other.execute("SELECT pg_advisory_lock(1)")
            driver = AsyncPsycopgDriver(dsn)
            await driver.start()
            close_with_loop(driver, lambda: None)
            async with asyncio.timeout(_BOUND):
                while not await _anyone_waits(other):
                    pass

    asyncio.run(scenario())


async def _anyone_waits(conn: psycopg.AsyncConnection[TupleRow]) -> bool:
    row = await (
        await conn.execute(
            "SELECT count(*) FROM pg_locks JOIN pg_stat_activity USING (pid) "
            "WHERE NOT granted AND datname = current_database()"
        )
    ).fetchone()
    return row is not None and row[0] > 0


async def _open_scenario(listener: socket.socket, conninfo: str) -> CancelledOpen:
    driver = AsyncPsycopgDriver(conninfo, min_size=1, timeout=_BOUND)
    task = asyncio.create_task(_open(driver))
    async with asyncio.timeout(_BOUND):
        accepted, _ = await asyncio.get_running_loop().sock_accept(listener)
    with accepted:  # a pool worker is connecting now
        task.cancel()
    # The peer is closed, so the attempt in flight fails at once and the pool can stop.
    try:
        outcome = await _open_outcome(task)
        return CancelledOpen(outcome, await _session_error(driver))
    finally:
        # A driver that left its pool open would leave pool tasks that never finish, and
        # asyncio.run would wait for them forever. Closing a closed pool does nothing.
        async with asyncio.timeout(_BOUND):
            await driver.__aexit__(None, None, None)


async def _open(driver: AsyncPsycopgDriver) -> None:
    await driver.__aenter__()


async def _open_outcome(task: asyncio.Task[None]) -> BaseException | None:
    try:
        async with asyncio.timeout(_BOUND):
            await task
    except (asyncio.CancelledError, TimeoutError, psycopg.Error, SessionUnavailable) as error:
        return error
    return None


async def _session_error(driver: AsyncPsycopgDriver) -> BaseException | None:
    try:
        async with asyncio.timeout(_BOUND), driver.session():
            return None
    except (TimeoutError, SessionUnavailable) as error:
        return error


def cancel_on_a_network_that_does_not_answer(dsn: str, how: How) -> tuple[bool, float]:
    """Cancel a pipeline whose server cannot be reached any more: whether the cancellation
    arrived, and after how many seconds."""
    with network_to(dsn) as network:
        return asyncio.run(_unanswered(network, how))


async def _unanswered(network: Network, how: How) -> tuple[bool, float]:
    async with AsyncPsycopgDriver(network.dsn, timeout=_BOUND) as driver:
        started: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        scope = anyio.CancelScope()
        task = asyncio.create_task(_in_session(driver, started, scope, _take_lock))
        await started
        network.stop_answering()
        await asyncio.sleep(0.05)  # the statement is on its way
        began = time.monotonic()
        _CANCEL[how](task, scope)
        outcome = await _outcome(task)
        seconds = time.monotonic() - began
        network.close()  # so that the pool need not wait for it either
        return isinstance(outcome, asyncio.CancelledError), seconds
