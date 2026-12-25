"""Both runners behind one call, over a scripted driver (#19). Nothing here imports psycopg: the unit
tests also run where there is no libpq (ADR-0013 decision 8). ``real_runs`` has the real driver.

``asks(...)`` is an engine that yields the given commands and keeps the replies, so a runner is
tested without the real engine. ``Script`` is the driver: it answers each round trip with the next
reply, or raises it, and writes down what happened.
"""

import time
from collections.abc import AsyncGenerator, Callable, Generator, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from typing import Any, Final, Literal

import anyio
import anyio.lowlevel

from platina.core.engine.commands import Command, Reply
from platina.core.engine.dialect import CompiledSQL
from platina.core.engine.result import ConsistencyToken, RunResult
from platina.drivers import interface as driver
from platina.runners.async_ import drive_async
from platina.runners.sync_ import drive_sync

type Variant = Literal["sync", "async"]
type Engine = Generator[Command, Reply, RunResult]

DONE: Final = RunResult("run-1", ConsistencyToken(None, None))
SELECT: Final = (CompiledSQL("SELECT 1"),)


# --------------------------------------------------------------------------- a scripted engine


@dataclass
class Asked:
    replies: list[Reply] = field(default_factory=list[Reply])
    closed: bool = False


def asks(asked: Asked, *commands: Command, error: Exception | None = None) -> Engine:
    try:
        for command in commands:
            asked.replies.append((yield command))
        if error is not None:
            raise error
        return DONE
    finally:
        asked.closed = True


# --------------------------------------------------------------------------- a scripted driver


class Script:
    """``replies``: one for each round trip; an exception is raised. ``opens``: one for each
    session, ``None`` when it opens."""

    def __init__(
        self,
        *replies: driver.Reply | Exception,
        opens: Sequence[Exception | None] = (),
        opens_after: float = 0,
    ) -> None:
        self._replies = iter(replies)
        self._opens = iter(opens)
        self._opens_after = opens_after
        self.log: list[str] = []
        self.sent: list[Sequence[driver.Statement]] = []
        self.timeouts: list[float | None] = []
        self.started: Callable[[], None] = lambda: None
        """Called when a round trip is under way (async only)."""

    def open(self, timeout: float | None) -> None:
        self.timeouts.append(timeout)
        time.sleep(self._opens_after)
        error = next(self._opens, None)
        if error is not None:
            raise error
        self.log.append("open")

    def send(self, statements: Sequence[driver.Statement]) -> driver.Reply:
        self.sent.append(statements)
        reply = next(self._replies, driver.Completed(()))
        self.log.append(type(reply).__name__)
        if isinstance(reply, Exception):
            raise reply
        return reply


class SyncScripted:
    def __init__(self, script: Script) -> None:
        self._script = script

    @contextmanager
    def session(self, max_wait: float | None = None, /) -> Iterator[driver.Session]:
        self._script.open(max_wait)
        try:
            yield self
        finally:
            self._script.log.append("release")

    def pipeline(self, statements: Sequence[driver.Statement], /) -> driver.Reply:
        return self._script.send(statements)

    def copy_in(self, statement: driver.Statement, rows: Any, /) -> driver.Reply:
        raise NotImplementedError


class AsyncScripted:
    def __init__(self, script: Script) -> None:
        self._script = script

    @asynccontextmanager
    async def session(
        self, max_wait: float | None = None, /
    ) -> AsyncGenerator[driver.AsyncSession]:
        await anyio.lowlevel.checkpoint()
        self._script.open(max_wait)
        try:
            yield self
        finally:
            await anyio.lowlevel.checkpoint()  # a release that is not shielded is cut off here
            self._script.log.append("release")

    async def pipeline(self, statements: Sequence[driver.Statement], /) -> driver.Reply:
        self._script.started()
        await anyio.lowlevel.checkpoint()
        return self._script.send(statements)

    async def copy_in(self, statement: driver.Statement, rows: Any, /) -> driver.Reply:
        raise NotImplementedError


def drive(
    variant: Variant, engine: Engine, script: Script, budget: timedelta | None = None
) -> RunResult:
    if variant == "sync":
        return drive_sync(engine, SyncScripted(script), usecase="pay", budget=budget)
    run = partial(drive_async, engine, AsyncScripted(script), usecase="pay", budget=budget)
    return anyio.run(run)


def cancelled_during(engine: Engine, script: Script) -> bool:
    """Run ``engine`` and cancel it while its first round trip is under way; whether the
    cancellation arrived."""

    async def scenario() -> bool:
        with anyio.CancelScope() as scope:
            script.started = scope.cancel
            await drive_async(engine, AsyncScripted(script), usecase="pay")
        return scope.cancelled_caught

    return anyio.run(scenario)


@dataclass
class Sleeps:
    """Stands in for the runners' ``sleep``: writes down how long, and waits for nothing."""

    seconds: list[float] = field(default_factory=list[float])

    def sync(self, seconds: float) -> None:
        self.seconds.append(seconds)

    async def anyio(self, seconds: float) -> None:
        self.seconds.append(seconds)


def cancelled_while_it_sleeps(engine: Engine, script: Script) -> bool:
    """Run ``engine``, whose first command is a long sleep, and cancel it; whether the
    cancellation arrived."""

    async def scenario() -> bool:
        with anyio.move_on_after(0.05) as scope:
            await drive_async(engine, AsyncScripted(script), usecase="pay")
        return scope.cancelled_caught

    return anyio.run(scenario)
