"""One query of the query path: its commands and its rows (design 4.6, 4.9).

It runs in a transaction in which nothing can be written, so SQL that a user wrote cannot either.
It is not retried: a read of one moment does not conflict, and a lost connection is the caller's
to see.
"""

from collections.abc import Generator
from dataclasses import dataclass
from datetime import timedelta

from platina.core.engine.commands import (
    Command,
    ConnectionLost,
    DeadlineReached,
    Pipeline,
    Ran,
    Reply,
    Result,
    StatementFailed,
)
from platina.core.engine.dialect import CompiledSQL, Dialect
from platina.core.errors import DatabaseError, RunTimeout, UsageError
from platina.core.plan.options import ReadLevel
from platina.core.plan.queries import ResultColumn, RowShape, rows_of


@dataclass(frozen=True, slots=True)
class ReadQuery:
    """A query, ready to run: its name for errors, the class of its rows and its statement."""

    name: str
    shape: RowShape
    statement: CompiledSQL


class NoRows(UsageError):
    """The text is no query. It may have been a ``COMMIT``, so the transaction is not trusted. The
    class tells the reader so; callers know it as a ``UsageError``."""


def run_query(
    query: ReadQuery,
    dialect: Dialect,
    /,
    *,
    begin: ReadLevel | None,
    commit: bool,
    budget: timedelta | None,
) -> Generator[Command, Reply, list[object]]:
    """The rows of ``query``, in one round trip. ``begin`` is ``None`` in a transaction that is
    open, and ``commit`` ends it."""
    limit = dialect.budget_of_a_wait if begin == "serializable" else dialect.budget
    before = (
        *(() if begin is None else (dialect.begin_read(begin),)),
        *(() if budget is None else (limit(),)),
    )
    after = (dialect.commit(),) if commit else ()
    reply = yield Pipeline((*before, query.statement, *after))
    match reply:
        case Ran(results):
            return _rows(query, results[len(before)], dialect)
        case StatementFailed(error=error) if budget is not None and (
            reply.deadline_passed or error.sqlstate == "57014"
        ):
            raise _timeout(query, budget, error.sqlstate) from error
        case StatementFailed() | ConnectionLost():
            raise reply.error
        case DeadlineReached(error=error):
            if budget is None:
                raise AssertionError("a query without a budget has no deadline")
            raise _timeout(query, budget, None, unreached=error) from error


def _rows(query: ReadQuery, result: Result, dialect: Dialect) -> list[object]:
    if isinstance(result.rows, DatabaseError):
        raise result.rows
    if not result.columns:
        raise NoRows(
            "the statement gives no rows",
            usecase=query.name,
            hint="a query reads; what writes or commits is a use case (`app.run`)",
        )
    columns = [ResultColumn(name, type_id) for name, type_id in result.columns]
    return rows_of(query.shape, columns, result.rows, dialect.result_kind, query=query.name)


def _timeout(
    query: ReadQuery,
    budget: timedelta,
    sqlstate: str | None,
    *,
    unreached: DatabaseError | None = None,
) -> RunTimeout:
    """``unreached``: why no connection could be had in that time."""
    return RunTimeout(
        f"the query's budget of {budget / timedelta(seconds=1):g}s ran out",
        budget=budget,
        stage="load",
        sqlstate=sqlstate,
        usecase=query.name,
        details=() if unreached is None else (("Database", str(unreached.args[0])),),
        hint="raise `timeout=`, or read less"
        if unreached is None
        else "the query got no connection to the database in that time",
    )
