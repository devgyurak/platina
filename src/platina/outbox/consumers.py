"""When a worker looks at the event log and at its jobs again (design 8.4; ADR-0020, ADR-0021).

What a pass, a take or a job does is the engine's (``platina.core.engine``), and running one is
``app``'s, which hands it in as a function (ADR-0001).
"""

import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from typing import Final, NamedTuple

import anyio
from anyio.abc import TaskGroup

from platina.core.engine.dialect import Job
from platina.core.engine.jobs import Taken
from platina.core.engine.passes import Pass
from platina.core.errors import PlatinaError, RunTimeout

type Advance = Callable[[], Awaitable[Pass]]
"""Runs one pass of a consumer."""

type Lane = Callable[[], Awaitable[PlatinaError]]
"""Goes on until it cannot any more, and says why."""

_LONGEST: Final = timedelta(seconds=30)
"""The longest wait after passes that failed."""
_SHORT: Final = 0.02


async def keep_up(lanes: Sequence[Lane], /) -> None:
    """Run every lane, each on its own, until the caller cancels. One that stops leaves the
    others at work; when all have, the error of the first is raised."""
    stopped: list[PlatinaError] = []

    async def one(lane: Lane) -> None:
        stopped.append(await lane())

    async with anyio.create_task_group() as group:
        for lane in lanes:
            group.start_soon(one, lane)
    if stopped:
        raise stopped[0]


async def follow(advance: Advance, poll: timedelta, /) -> PlatinaError:
    """Pass after pass of a consumer that writes a read model."""
    failures = 0
    while True:
        ended = await advance()
        if ended.outcome == "stopped" and ended.error is not None:
            return ended.error
        failures = failures + 1 if ended.outcome == "failed" else 0
        await anyio.sleep(pause(ended, failures, poll).total_seconds())


class Jobs(NamedTuple):
    """The jobs of a handler, or those of the use cases."""

    read: Advance | None
    """Makes jobs of the events that are new; a use case needs none."""
    take: Callable[[int], Awaitable[Taken]]
    do: Callable[[Job], Awaitable[object]]
    """Raises nothing: how a job ended is written down."""


async def work_off(jobs: Jobs, slots: int, poll: timedelta, /) -> PlatinaError:
    """Do up to ``slots`` jobs at a time. It looks again after ``poll``, and as soon as one ends:
    the next of the same key may begin then. When it stops, the jobs it has are finished first."""
    busy = failures = 0
    freed = anyio.Event()

    async def one(job: Job) -> None:
        nonlocal busy
        try:
            await jobs.do(job)
        finally:
            busy -= 1
            freed.set()

    async def until_stopped(group: TaskGroup) -> PlatinaError:
        nonlocal busy, failures, freed
        while True:
            freed = anyio.Event()
            read = None if jobs.read is None else await jobs.read()
            if read is not None and read.outcome == "stopped" and read.error is not None:
                return read.error
            free = slots - busy
            taken = await jobs.take(free) if free else Taken()
            if taken.error is not None and not taken.passing:
                return taken.error
            for job in taken.jobs:
                busy += 1
                group.start_soon(one, job)
            failed = taken.error is not None or (read is not None and read.outcome == "failed")
            failures = failures + 1 if failed else 0
            if (
                not failed
                and busy < slots
                and (taken.more or (read is not None and read.more) or not free)
            ):
                continue
            wait = _longer(failures, poll).total_seconds() if busy < slots else None
            with anyio.move_on_after(wait):
                await freed.wait()

    stopped: list[PlatinaError] = []
    async with anyio.create_task_group() as group:
        stopped.append(await until_stopped(group))
    return stopped[0]


def pause(ended: Pass, failures: int, poll: timedelta, /) -> timedelta:
    """How long a consumer waits after a pass: not at all when it can go on, and longer after
    each of ``failures`` in a row."""
    if ended.outcome == "applied" and ended.more:
        return timedelta(0)
    return _longer(failures, poll)


def _longer(failures: int, poll: timedelta) -> timedelta:
    factor: int = 2 ** min(failures, 10)
    return min(poll * factor, max(poll, _LONGEST))


class Waiting:
    """Waiting until every event that is committed was read."""

    def __init__(self, budget: timedelta, /) -> None:
        self._budget = budget
        self._until = time.monotonic() + budget.total_seconds()

    def ends(self, reader: str, ended: Pass, /) -> bool:
        """Whether ``reader`` has, after a pass. An error of the pass is raised, and so is the end
        of the budget."""
        if ended.outcome in ("failed", "stopped") and ended.error is not None:
            raise ended.error
        if ended.outcome in ("applied", "idle") and not ended.more and ended.held is None:
            return True
        why = "" if ended.held is None else ": a transaction that began before one is open"
        self.require(f"{reader} has not read every event", why)
        return False

    @property
    def over(self) -> bool:
        return time.monotonic() >= self._until

    def require(self, late: str, why: str = "", /) -> None:
        """Raise ``RunTimeout`` once the budget is over."""
        if self.over:
            raise RunTimeout(
                f"{late} within {self._budget / timedelta(seconds=1):g}s{why}",
                budget=self._budget,
                stage="load",
                hint="end the transactions that other connections left open, or raise `timeout=`",
            )

    def pause(self, ended: Pass, /) -> float:
        """Seconds until the next pass."""
        return 0 if ended.outcome == "applied" and ended.more else _SHORT
