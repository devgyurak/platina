"""Async psycopg driver: a pool of autocommit connections, one pipeline per round trip, COPY.

``sync_.py`` is generated from ``async_.py`` by ``tools/syncgen.py``. ADR-0013.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from functools import partial
from time import monotonic
from types import TracebackType
from typing import Any, Self

import psycopg
from psycopg import AsyncCursor
from psycopg.adapt import AdaptersMap
from psycopg.rows import TupleRow
from psycopg_pool import AsyncConnectionPool

from platina.drivers.interface import (
    AsyncSession,
    Completed,
    Lost,
    Reply,
    SessionUnavailable,
    Statement,
    StatementResult,
    UnreadableRows,
    settle,
)
from platina.drivers.psycopg._common import (
    IN_TRANSACTION,
    SESSION_SETTINGS,
    Abandon,
    Connecting,
    Propagate,
    any_fault_of,
    columns_of,
    connection_kwargs,
    copy_query_of,
    fault_of,
    no_connection,
    query_of,
    unclean,
    verdict,
)
from platina.drivers.psycopg._interrupt import InterruptibleConnection, interruptible
from platina.drivers.shield import shielded


class AsyncPsycopgDriver:
    """A pool of autocommit connections; ``session()`` lends one out.

    Use as ``async with AsyncPsycopgDriver(dsn) as driver:``, which opens the pool (waiting for
    ``min_size`` connections, at most ``timeout`` seconds) and closes it on exit; ``start()`` and
    ``close()`` do the same without the wait. ``timeout`` also bounds each ``session()``'s wait
    for a connection; ``max_size`` defaults to ``min_size``. ``adapters`` is copied when the driver
    is built: what is registered on it later is not seen.
    """

    def __init__(
        self,
        conninfo: str,
        *,
        min_size: int = 1,
        max_size: int | None = None,
        adapters: AdaptersMap | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._timeout = timeout
        self._connecting = Connecting()
        self._pool: AsyncConnectionPool[InterruptibleConnection] = AsyncConnectionPool(
            conninfo,
            connection_class=_reporting(self._connecting),
            min_size=min_size,
            max_size=max_size,
            kwargs=connection_kwargs(adapters),
            configure=_configure,
            timeout=timeout,
            open=False,
        )
        self._drained_at = 0.0
        """When a lost connection last made the pool replace its idle ones (``monotonic``)."""

    async def __aenter__(self) -> Self:
        try:
            await self._pool.open(wait=True, timeout=self._timeout)
        except BaseException as e:
            await self._pool.close()  # an interrupted open would leave the pool connecting
            if isinstance(e, psycopg.Error):
                raise SessionUnavailable(no_connection(e, self._connecting.failed)) from e
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def start(self) -> None:
        """Open the pool without waiting for a connection: the first ``session()`` waits."""
        await self._pool.open(wait=False)

    async def close(self) -> None:
        """Close the pool. A connection that is lent is closed when it comes back."""
        with shielded():
            await self._pool.close()

    async def drain(self) -> None:
        """Close the idle connections; the pool opens others for them, unless it is closed next."""
        await self._pool.drain()

    @asynccontextmanager
    async def session(self, max_wait: float | None = None, /) -> AsyncGenerator[AsyncSession]:
        """Lend a connection for one run; it goes back clean on every path (ADR-0013)."""
        limit = self._timeout if max_wait is None else min(max_wait, self._timeout)
        try:
            conn = await self._pool.getconn(limit)
        except psycopg.Error as e:
            raise SessionUnavailable(no_connection(e, self._connecting.failed)) from e
        self._connecting.done()  # an older failure is not why the next session gets none
        session, lent_at = _AsyncPsycopgSession(conn), monotonic()
        try:
            yield session
        finally:
            with shielded():
                try:
                    if session.lost and lent_at > self._drained_at:
                        # After a failover the idle ones are gone too. Not ``pool.check()``, which
                        # asks each of them and waits as long as the network takes to answer.
                        self._drained_at = monotonic()
                        await self.drain()
                finally:
                    await _release(self._pool, conn)


class _AsyncPsycopgSession:
    def __init__(self, conn: InterruptibleConnection) -> None:
        self._conn = conn
        self.lost = False
        """The connection broke, and was not closed by this side."""

    async def pipeline(self, statements: Sequence[Statement], /) -> Reply:
        return await interruptible(self._conn, partial(self._pipeline, statements))

    async def copy_in(self, statement: Statement, rows: Sequence[Sequence[object]], /) -> Reply:
        return await interruptible(self._conn, partial(self._copy_in, statement, rows))

    async def _pipeline(self, statements: Sequence[Statement]) -> Reply:
        conn = self._conn
        cursors: list[AsyncCursor[TupleRow]] = []
        in_block: Exception | None = None
        at_exit: Exception | None = None
        try:
            async with conn.pipeline():
                for statement in statements:
                    cursor = conn.cursor()
                    cursors.append(cursor)
                    try:
                        await cursor.execute(query_of(statement), statement.params)
                    except Exception as e:
                        # Stop sending and let the block close normally: an error escaping it
                        # would make psycopg drop a server error of an earlier statement. Not
                        # only psycopg's: a caller's loader raising while results arrive too.
                        in_block = e
                        break
        except Exception as e:  # psycopg's, or a caller's loader raising at the exit
            at_exit = e
        received = await _received(cursors)
        stopped = cursors[len(received)] if len(received) < len(cursors) else None
        match verdict(
            unclean=unclean(conn),
            statements=len(statements),
            sent=len(cursors),
            received=received,
            stopped_ran=stopped is not None and stopped.pgresult is not None,
            in_block=in_block,
            at_exit=at_exit,
        ):
            case Propagate(error):
                raise error  # a programming error (ADR-0013 decision 3)
            case Abandon(fault):
                self.lost = conn.broken
                await conn.close()  # nothing more can be known or run on it
                return Lost(received, fault)
            case reply:
                return reply

    async def _copy_in(self, statement: Statement, rows: Sequence[Sequence[object]]) -> Reply:
        conn = self._conn
        try:
            cursor = conn.cursor()
            async with cursor.copy(copy_query_of(statement), statement.params or None) as copy:
                for row in rows:
                    await copy.write_row(row)
        except psycopg.Error as e:
            if unclean(conn):
                self.lost = conn.broken
                await conn.close()
                return Lost((), fault_of(e))
            return settle((), fault_of(e), lost=False)
        return Completed((StatementResult(cursor.statusmessage or "", cursor.rowcount, ()),))


async def _received(cursors: Sequence[AsyncCursor[TupleRow]]) -> tuple[StatementResult, ...]:
    """The results that arrived: the cursors up to the first one without a complete result.

    psycopg stores no result on a statement that failed or was not run, nor on the statements
    after it; a cursor whose result could not be set up (a caller's loader raising in its
    constructor) holds a ``pgresult`` without a command tag - its statement ran, and ``verdict``
    reports that as ``Lost``. After a lost connection results that the server sent may be
    missing too (ADR-0013). Rows that cannot be loaded later are reported on their statement,
    which keeps its status.
    """
    results: list[StatementResult] = []
    for cursor in cursors:
        # No result, or one whose setup failed half way (no command tag: F3's loader case, always
        # under Lost): neither proves anything, so the received prefix ends there. psycopg gives
        # no command tag without a result either; the first test is defensive.
        if cursor.pgresult is None or not cursor.statusmessage:
            break
        rows = await _rows(cursor)
        results.append(
            StatementResult(cursor.statusmessage, cursor.rowcount, rows, columns_of(cursor))
        )
    return tuple(results)


async def _rows(cursor: AsyncCursor[TupleRow]) -> tuple[tuple[object, ...], ...] | UnreadableRows:
    if cursor.description is None:
        return ()
    try:
        return tuple(await cursor.fetchall())
    except Exception as e:  # a loader runs after the statement ran: report, never raise
        return UnreadableRows(any_fault_of(e))


def _reporting(connecting: Connecting) -> type[InterruptibleConnection]:
    class Reporting(InterruptibleConnection):
        @classmethod
        async def connect(cls, *args: Any, **kwargs: Any) -> Self:
            try:
                conn = await super().connect(*args, **kwargs)
            except psycopg.Error as e:
                connecting.missed(e)
                raise
            except BaseException as e:
                # The pool logs it, and its traceback has the half-made connection, which would stay
                # open for as long as a log handler keeps the record.
                e.__traceback__ = None
                raise
            connecting.done()
            return conn

    return Reporting


async def _configure(conn: InterruptibleConnection) -> None:
    try:
        await conn.execute(SESSION_SETTINGS)
    except BaseException:
        # The pool drops it as it is. When the event loop ends here, no later garbage collection may
        # come, and the server would keep the connection.
        await conn.close()
        raise


async def _release(
    pool: AsyncConnectionPool[InterruptibleConnection], conn: InterruptibleConnection
) -> None:
    """Return ``conn`` idle, or closed so that the pool replaces it - on every path.

    Idle: returned as is. In a transaction (open or aborted): rolled back, closed if that fails or
    is interrupted. Anything else (broken, a round trip still active, unknown): closed without a
    ``ROLLBACK``, which could block on a connection in that state. Never ``pool.connection()``:
    its clean exit commits an open transaction.
    """
    try:
        if unclean(conn):
            await conn.close()
        elif conn.info.transaction_status in IN_TRANSACTION:
            try:
                await conn.rollback()
            except psycopg.Error:
                await conn.close()
            except BaseException:
                await conn.close()
                raise
    finally:
        await pool.putconn(conn)
