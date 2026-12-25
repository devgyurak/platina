"""When the consumers of the event log look at it again (design 8.4, ADR-0020).

What a pass does is the engine's (``platina.core.engine.consume``), and running one is ``app``'s,
which hands it in as a function (ADR-0001).
"""

import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from typing import Final

import anyio

from platina.core.engine.consume import Pass
from platina.core.errors import PlatinaError, RunTimeout

type Advance = Callable[[], Awaitable[Pass]]
"""Runs one pass of a consumer."""

_LONGEST: Final = timedelta(seconds=30)
"""The longest wait after passes that failed."""
_SHORT: Final = 0.02


async def keep_up(consumers: Sequence[Advance], poll: timedelta, /) -> None:
    """Run every consumer, each on its own, until the caller cancels. One that stops leaves the
    others at work; when all have, the error of the first is raised."""
    stopped: list[PlatinaError] = []

    async def one(advance: Advance) -> None:
        failures = 0
        while True:
            ended = await advance()
            if ended.outcome == "stopped" and ended.error is not None:
                stopped.append(ended.error)
                return
            failures = failures + 1 if ended.outcome == "failed" else 0
            await anyio.sleep(pause(ended, failures, poll).total_seconds())

    async with anyio.create_task_group() as group:
        for advance in consumers:
            group.start_soon(one, advance)
    if stopped:
        raise stopped[0]


def pause(ended: Pass, failures: int, poll: timedelta, /) -> timedelta:
    """How long a consumer waits after a pass: not at all when it can go on, and longer after
    each of ``failures`` in a row."""
    if ended.outcome == "applied" and ended.more:
        return timedelta(0)
    factor: int = 2 ** min(failures, 10)
    return min(poll * factor, max(poll, _LONGEST))


class Waiting:
    """Waiting until a consumer has applied every event that is committed."""

    def __init__(self, budget: timedelta, /) -> None:
        self._budget = budget
        self._until = time.monotonic() + budget.total_seconds()

    def ends(self, projection: str, ended: Pass, /) -> bool:
        """Whether it has, after a pass. An error of the pass is raised, and so is the end of the
        budget."""
        if ended.outcome in ("failed", "stopped") and ended.error is not None:
            raise ended.error
        if ended.outcome in ("applied", "idle") and not ended.more and ended.held is None:
            return True
        if time.monotonic() >= self._until:
            why = "" if ended.held is None else ": a transaction that began before one is open"
            raise RunTimeout(
                f"the projection {projection} has not applied every event within "
                f"{self._budget / timedelta(seconds=1):g}s{why}",
                budget=self._budget,
                stage="load",
                hint="end the transactions that other connections left open, or raise `timeout=`",
            )
        return False

    def pause(self, ended: Pass, /) -> float:
        """Seconds until the next pass."""
        return 0 if ended.outcome == "applied" and ended.more else _SHORT
