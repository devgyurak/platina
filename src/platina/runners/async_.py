"""The async runner: it turns the engine's commands into round trips (design 10.5).

It decides nothing: no retry, no reading of an SQLSTATE. ``sync_.py`` is generated from
``async_.py`` by ``tools/syncgen.py``.
"""

from collections.abc import AsyncGenerator, Generator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from functools import partial
from types import MappingProxyType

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
from platina.drivers.errors import Constraints, database_error
from platina.drivers.interface import (
    AsyncSession,
    AsyncSessionSource,
    Completed,
    SessionUnavailable,
)
from platina.drivers.shield import shielded
from platina.runners._common import Deadline, ErrorOf, facts


async def drive_async[T](
    engine: Generator[Command, Reply, T],
    source: AsyncSessionSource,
    /,
    *,
    usecase: str,
    constraints: Constraints = MappingProxyType({}),
    budget: timedelta | None = None,
) -> T:
    """Run ``engine`` to its end. The budget counts from here, so waiting for a connection is
    part of it; it is the one the engine was made with, which has no clock of its own.
    ``usecase`` is the name that database errors carry; from the name of a constraint,
    ``constraints`` gives them an entity and a field."""
    async with held_async(source, constraints=constraints, budget=budget) as held:
        return await held.run(engine, usecase)


@asynccontextmanager
async def held_async(
    source: AsyncSessionSource,
    /,
    *,
    constraints: Constraints = MappingProxyType({}),
    budget: timedelta | None = None,
) -> AsyncGenerator[AsyncHeldSession]:
    """One session for the engines that run in the block, one after the other. The budget is
    that of the block."""
    held = AsyncHeldSession(source, constraints, Deadline(budget))
    try:
        yield held
    finally:
        await held.release()


class AsyncHeldSession:
    """The one session of a run, replaced when its connection is lost."""

    def __init__(
        self, source: AsyncSessionSource, constraints: Constraints, deadline: Deadline
    ) -> None:
        self._source = source
        self._constraints = constraints
        self._error_of: ErrorOf = partial(database_error, usecase=None, constraints=constraints)
        self._deadline = deadline
        self._stack = AsyncExitStack()
        self._session: AsyncSession | None = None

    async def run[T](self, engine: Generator[Command, Reply, T], usecase: str, /) -> T:
        self._error_of = partial(database_error, usecase=usecase, constraints=self._constraints)
        try:
            command = next(engine)
            while True:
                reply = await self._answer(command)
                try:
                    command = engine.send(reply)
                except StopIteration as stop:
                    result: T = stop.value
                    return result
        finally:
            engine.close()

    async def _answer(self, command: Command) -> Reply:
        if self._deadline.stops(command):
            return DeadlineReached()
        if isinstance(command, Sleep):
            await sleep(command.seconds)
            return Ran()
        try:
            session = self._session or await self._acquire(bounded=command.bounded)
        except SessionUnavailable as unavailable:
            error = self._error_of(unavailable.fault)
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
        answered = facts(reply, self._error_of, self._deadline)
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
