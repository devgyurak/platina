"""The async runner: it turns the engine's commands into round trips (design 10.5).

It decides nothing: no retry, no reading of an SQLSTATE. ``sync_.py`` is generated from
``async_.py`` by ``tools/syncgen.py``.
"""

from collections.abc import Generator
from contextlib import AsyncExitStack
from datetime import timedelta

from anyio import sleep

from platina.core.engine.commands import (
    Command,
    CommitBatch,
    ConnectionLost,
    DeadlineReached,
    Ran,
    Reply,
    Rollback,
    Sleep,
)
from platina.core.engine.result import RunResult
from platina.drivers.errors import database_error
from platina.drivers.interface import (
    AsyncSession,
    AsyncSessionSource,
    Completed,
    SessionUnavailable,
)
from platina.drivers.shield import shielded
from platina.runners._common import Deadline, facts


async def drive_async(
    engine: Generator[Command, Reply, RunResult],
    source: AsyncSessionSource,
    /,
    *,
    usecase: str,
    budget: timedelta | None = None,
) -> RunResult:
    """Run ``engine`` to its end. The budget counts from here, so waiting for a connection is
    part of it; it is the one the engine was made with, which has no clock of its own.
    ``usecase`` is the name that database errors carry."""
    held = _AsyncHeldSession(source, usecase, Deadline(budget))
    try:
        command = next(engine)
        while True:
            reply = await held.answer(command)
            try:
                command = engine.send(reply)
            except StopIteration as stop:
                result: RunResult = stop.value
                return result
    finally:
        engine.close()
        await held.release()


class _AsyncHeldSession:
    """The one session of a run, replaced when its connection is lost."""

    def __init__(self, source: AsyncSessionSource, usecase: str, deadline: Deadline) -> None:
        self._source = source
        self._usecase = usecase
        self._deadline = deadline
        self._stack = AsyncExitStack()
        self._session: AsyncSession | None = None

    async def answer(self, command: Command) -> Reply:
        if self._deadline.stops(command):
            return DeadlineReached()
        if isinstance(command, Sleep):
            await sleep(command.seconds)
            return Ran()
        try:
            session = self._session or await self._acquire(bounded=command.bounded)
        except SessionUnavailable as unavailable:
            error = database_error(unavailable.fault, usecase=self._usecase)
            if self._deadline.stops(command):
                return DeadlineReached(error)
            return ConnectionLost((), error)
        if self._deadline.stops(command):  # the wait for a connection took the rest
            return DeadlineReached()
        statements = self._deadline.bind(command.statements)
        if isinstance(command, (CommitBatch, Rollback)):
            with shielded():
                reply = await session.pipeline(statements)
        else:
            reply = await session.pipeline(statements)
        answered = facts(reply, self._usecase, self._deadline)
        if isinstance(answered, ConnectionLost) or (
            isinstance(command, Rollback) and not isinstance(reply, Completed)
        ):
            await self.release()  # the next command gets a new session
        return answered

    async def _acquire(self, *, bounded: bool) -> AsyncSession:
        max_wait = self._deadline.remaining() if bounded else None
        self._session = await self._stack.enter_async_context(self._source.session(max_wait))
        return self._session

    async def release(self) -> None:
        """Give the connection back. The driver rolls back what is still open."""
        self._session = None
        with shielded():
            await self._stack.aclose()
