"""What both runners share: the deadline, the driver's replies as facts, and the real sources."""

import random
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Final

from platina.core.engine.commands import (
    Command,
    ConnectionLost,
    Ran,
    Reply,
    Result,
    Sleep,
    StatementFailed,
    with_budget,
)
from platina.core.engine.dialect import CompiledSQL
from platina.core.engine.run import Sources
from platina.core.errors import DatabaseError
from platina.drivers import interface as driver

_LONGEST: Final = (2**31 - 1) / 1000
"""Seconds PostgreSQL's ``statement_timeout`` can have, almost 25 days. A longer budget is kept by
the runner's own clock alone."""


def real_sources() -> Sources:
    """The sources of a real run (ADR-0002); a test passes its own."""
    return Sources(ids=uuid.uuid7, clock=lambda: datetime.now(UTC), jitter=random.random)


class Deadline:
    """When the run's budget ends; never, without one."""

    def __init__(self, budget: timedelta | None, /) -> None:
        self._end = None if budget is None else monotonic() + budget.total_seconds()

    def remaining(self) -> float | None:
        return None if self._end is None else self._end - monotonic()

    def stops(self, command: Command, /) -> bool:
        """Whether ``command`` may not begin: the time is over, or a sleep would outlast it."""
        remaining = self.remaining()
        if not command.bounded or remaining is None:
            return False
        return remaining <= (command.seconds if isinstance(command, Sleep) else 0)

    @property
    def passed(self) -> bool:
        remaining = self.remaining()
        return remaining is not None and remaining <= 0

    def bind(self, statements: Sequence[CompiledSQL], /) -> Sequence[CompiledSQL]:
        """``statements`` with the time that is left."""
        remaining = self.remaining()
        if remaining is None:
            return statements
        return with_budget(statements, timedelta(seconds=min(remaining, _LONGEST)))


type ErrorOf = Callable[[driver.DatabaseFault], DatabaseError]
"""The public error for a driver's fault in this run."""


def facts(reply: driver.Reply, error_of: ErrorOf, deadline: Deadline, /) -> Reply:
    """The driver's reply as the engine reads it."""
    results = tuple(_result(one, error_of) for one in reply.results)
    match reply:
        case driver.Completed():
            return Ran(results)
        case driver.Failed(fault=fault):
            error = error_of(fault)
            return StatementFailed(results, error, deadline.passed, fault.source_file)
        case driver.Lost(fault=fault):
            return lost(results, error_of(fault))


def lost(results: tuple[Result, ...], error: DatabaseError, /) -> ConnectionLost:
    error.connection_lost = True
    return ConnectionLost(results, error)


def _result(one: driver.StatementResult, error_of: ErrorOf) -> Result:
    if isinstance(one.rows, driver.UnreadableRows):
        return Result(one.status, error_of(one.rows.fault), one.columns)
    return Result(one.status, one.rows, one.columns)
