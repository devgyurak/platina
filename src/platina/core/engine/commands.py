"""What the engine asks of a runner, and what it is told (design 10.5, ADR-0008, ADR-0013).

A command holds complete statements, so a runner needs no SQL and makes no decision: it sends the
statements of one command in one round trip and reports what happened. ``bounded`` says whether
the run's deadline applies before the command; the runner compares clocks and nothing else.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import ClassVar

from platina.core.engine.dialect import CompiledSQL, RemainingMs
from platina.core.errors import DatabaseError

# --------------------------------------------------------------------------- commands


@dataclass(frozen=True, slots=True)
class Pipeline:
    """Read: a load stage, whose first one begins the transaction and claims the run ID, or a
    query."""

    statements: tuple[CompiledSQL, ...]
    bounded: ClassVar[bool] = True


@dataclass(frozen=True, slots=True)
class CommitBatch:
    """Write, ``COMMIT`` and read the position it reached. Shielded from cancellation: once it is
    sent, only its reply says whether it committed."""

    statements: tuple[CompiledSQL, ...]
    bounded: ClassVar[bool] = True


@dataclass(frozen=True, slots=True)
class Rollback:
    """End the transaction. Shielded from cancellation. Its reply is not read: a runner closes a
    session whose rollback failed and takes a new one, which ends the transaction too."""

    statements: tuple[CompiledSQL, ...]
    bounded: ClassVar[bool] = False


@dataclass(frozen=True, slots=True)
class ResolveClaim:
    """After a lost commit: begin and claim the run ID again, in a session of its own if the old
    one is gone. It waits for the earlier transaction to end."""

    statements: tuple[CompiledSQL, ...]
    bounded: ClassVar[bool] = False


@dataclass(frozen=True, slots=True)
class StoredResult:
    """Read what an earlier run with the caller's key stored, in a READ COMMITTED transaction of
    its own: never inside the one that claimed the key (design 8.3)."""

    statements: tuple[CompiledSQL, ...]
    bounded: ClassVar[bool] = False


@dataclass(frozen=True, slots=True)
class FreshLsn:
    """Read a position at or after a commit whose own was lost, outside any transaction."""

    statements: tuple[CompiledSQL, ...]
    bounded: ClassVar[bool] = False


@dataclass(frozen=True, slots=True)
class Sleep:
    """Wait. A bounded sleep that would end past the deadline is not begun."""

    seconds: float
    bounded: bool = True


type Command = Pipeline | CommitBatch | Rollback | ResolveClaim | StoredResult | FreshLsn | Sleep


def with_budget(
    statements: Sequence[CompiledSQL], remaining: timedelta, /
) -> tuple[CompiledSQL, ...]:
    """``statements`` with the remaining time in place of ``REMAINING_MS``: whole milliseconds,
    rounded up and at least 1, because 0 would switch PostgreSQL's timeout off."""
    ms = max(1, -(-remaining // timedelta(milliseconds=1)))
    return tuple(_with_ms(one, str(ms)) for one in statements)


def _with_ms(statement: CompiledSQL, ms: str) -> CompiledSQL:
    match statement.params:
        case (RemainingMs.REMAINING_MS,):
            return replace(statement, params=(ms,))
        case (RemainingMs.IN_TEXT,):
            return CompiledSQL(statement.sql.replace(RemainingMs.IN_TEXT.value, ms))
        case _:
            return statement


# --------------------------------------------------------------------------- replies


@dataclass(frozen=True, slots=True)
class Result:
    """What one statement returned. ``rows`` is an error when the statement ran and a value could
    not be read into Python."""

    status: str
    rows: Sequence[tuple[object, ...]] | DatabaseError = ()
    columns: tuple[tuple[str, int], ...] = ()
    """The name of each column of the rows and the database's ID of its type."""


@dataclass(frozen=True, slots=True)
class Ran:
    """Every statement ran, or the sleep ended."""

    results: tuple[Result, ...] = ()


@dataclass(frozen=True, slots=True)
class StatementFailed:
    """The statement after ``results`` failed; the ones after it did not run."""

    results: tuple[Result, ...]
    error: DatabaseError
    deadline_passed: bool = False
    source_file: str | None = None
    """The file of the server's source code that raised the error, if the server said so."""

    @property
    def at(self) -> int:
        return len(self.results)


@dataclass(frozen=True, slots=True)
class ConnectionLost:
    """The connection is gone, or none could be had. The statements of ``results`` ran; nothing is
    known of the others."""

    results: tuple[Result, ...]
    error: DatabaseError


@dataclass(frozen=True, slots=True)
class DeadlineReached:
    """The deadline had passed before the command, which was not begun. ``error`` is what kept a
    connection from being opened in that time."""

    error: DatabaseError | None = None


type Reply = Ran | StatementFailed | ConnectionLost | DeadlineReached
