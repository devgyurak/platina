"""A round trip that a cancellation ends on the server too (engine rule 4).

An anyio scope that is cancelled interrupts every ``await`` in it, not only the first. psycopg cleans
up after a cancellation - it asks the server to end the statement and reads its answer - and that would
be cut off as well: the connection is closed, and the statement runs on in its open transaction, with
its locks. So from the moment psycopg starts to clean up, the rest of the round trip is shielded. A
second ``task.cancel()`` in that time is not held back: it closes the connection, and what still runs
on the server ends by itself, or at the ``statement_timeout`` of a run with a budget.

The async driver uses ``interruptible`` and ``InterruptibleConnection``; in the sync one the generator
(``tools/syncgen.py``) writes ``uninterrupted`` and ``PlainConnection``.
"""

from collections.abc import Awaitable, Callable
from typing import Final

import anyio
import anyio.lowlevel
from psycopg import AsyncConnection, Connection
from psycopg.rows import TupleRow

GRACE: Final = 2.0
"""Seconds in which the server has to end a cancelled statement. After them its connection is closed,
because a network that does not answer would hold the caller for as long as it likes."""


class InterruptibleConnection(AsyncConnection[TupleRow]):
    round_trip: anyio.CancelScope | None = None

    async def cancel_safe(self, *, timeout: float = 30.0) -> None:  # noqa: ASYNC109 - psycopg's signature
        """What psycopg calls first when a wait of it is interrupted."""
        scope = self.round_trip
        if scope is not None:
            scope.shield = True
            scope.deadline = anyio.current_time() + GRACE
        await super().cancel_safe(timeout=timeout)


PlainConnection = Connection[TupleRow]


async def interruptible[T](
    conn: InterruptibleConnection, round_trip: Callable[[], Awaitable[T]], /
) -> T:
    """``round_trip()`` on ``conn``; it leaves the connection usable, or closed, when a cancellation
    ends it."""
    with anyio.CancelScope() as scope:
        conn.round_trip = scope
        try:
            return await round_trip()
        finally:
            conn.round_trip = None
    # The grace ran out, and the scope took the cancellation for one of its own deadline (anyio
    # before 4.16 always does). It was the caller's: an enclosing scope raises it again, and a
    # ``task.cancel()``, which arrives only once, is raised here.
    await anyio.lowlevel.checkpoint()
    raise anyio.get_cancelled_exc_class()


def uninterrupted[T](_conn: Connection[TupleRow], round_trip: Callable[[], T], /) -> T:
    return round_trip()
