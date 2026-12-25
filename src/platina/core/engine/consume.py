"""One pass of a consumer of the event log: read, apply, move on (design 4.10, 8.4; ADR-0020).

A pass reads the events after the consumer's place in a transaction of its own, and writes what
they do together with the new place in a second one. So whatever happens to a pass, the place says
which events the read model has, and the next pass begins there: nothing has to be undone and no
outcome is asked for again. A consumer never goes past an event that it cannot apply.
"""

from collections.abc import Generator, Sequence
from typing import Final, Literal, NamedTuple

from platina.core.engine.commands import (
    Command,
    CommitBatch,
    ConnectionLost,
    Pipeline,
    Ran,
    Reply,
    Rollback,
    StatementFailed,
)
from platina.core.engine.dialect import Dialect, LogRow, Place
from platina.core.engine.passes import Consumer, Pass, age_of, ahead, passes, stopped, unread
from platina.core.engine.projections import Rows, project
from platina.core.errors import DatabaseError, PlatinaError, UsageError
from platina.core.plan.options import REPEATABLE_READ
from platina.core.plan.projections import ProjectionRecord
from platina.core.planner.payload import event_of
from platina.core.planner.upserts import plan_upserts
from platina.core.schema.entities import EventInfo

BATCH: Final = 1000
"""How many events a pass looks at, and so how many can be in one transaction."""


class _Logged(NamedTuple):
    place: Place
    event: object
    age: float


class _Failure(NamedTuple):
    outcome: Literal["moved", "failed", "refused", "unplaced"]
    """``refused``: the database or the plan does not take what an event writes. ``unplaced``:
    the database does not take the consumer's place."""
    error: Exception


_CONFLICTS: Final = frozenset({"40001", "40P01"})


def consume(
    record: ProjectionRecord, info: EventInfo, dialect: Dialect, /
) -> Generator[Command, Reply, Pass]:
    """Apply the next events of ``info``'s type to the read model of ``record``. It raises
    nothing: how it ended is in the :class:`Pass`."""
    who = Consumer(f"the projection {record.name}", record.target.cls, record.location)
    reply = yield Pipeline(dialect.read_log(record.name, info.name, BATCH))
    if not isinstance(reply, Ran):
        return unread(who, reply, "the event log cannot be read")
    found = reply.results[1].rows
    if isinstance(found, DatabaseError):
        return Pass("stopped", error=stopped(who, found, "the event log cannot be read"))
    return (
        yield from _applied(who, record, info, dialect, [dialect.log_row(row) for row in found])
    )


def _applied(
    who: Consumer,
    record: ProjectionRecord,
    info: EventInfo,
    dialect: Dialect,
    log: Sequence[LogRow],
) -> Generator[Command, Reply, Pass]:
    head = log[0]
    held = age_of(head.held)
    if head.ahead is not None:
        return Pass("stopped", held=held, error=ahead(who, head.ahead))
    logged, rows, refused = _read(record, info, log)
    upto = head.upto if refused is None else (logged[-1].place if logged else head.at)
    done, failure = len(logged), None
    if upto != head.at:
        failure = yield from _write(record, dialect, rows, head.at, upto)
        done = 0 if failure is not None else done
    if failure is not None and failure.outcome == "refused" and logged:
        # One of them is the cause: each on its own, the first that fails is the one.
        done, failure = yield from _one_by_one(record, dialect, logged, head.at)
        if failure is not None and failure.outcome == "refused":
            refused = _Refused(logged[done].place, logged[done].age, failure.error)
            failure = None
    if failure is not None:
        lag = age_of(logged[done].age if done < len(logged) else head.more)
        match failure.outcome:
            case "unplaced" | "refused":  # nothing but the place was written
                what = "its place in the event log cannot be written"
                error = stopped(who, failure.error, what)
                return Pass("stopped", done, lag=lag, held=held, error=error)
            case "moved" | "failed":
                kept = failure.error if isinstance(failure.error, PlatinaError) else None
                return Pass(failure.outcome, done, lag=lag, held=held, error=kept)
    if refused is not None:
        what = "it cannot apply an event, and does not go past it"
        error = stopped(who, refused.error, what, (info.name, refused.place))
        return Pass("stopped", done, lag=age_of(refused.age), held=held, error=error)
    if upto == head.at:
        return Pass("idle", lag=held, held=held)
    lag = held if head.more is None else age_of(head.more)
    return Pass("applied", done, more=head.more is not None, lag=lag, held=held)


class _Refused(NamedTuple):
    """An event that cannot be applied."""

    place: Place
    age: float
    error: Exception


def _read(
    record: ProjectionRecord, info: EventInfo, log: Sequence[LogRow]
) -> tuple[list[_Logged], Rows, _Refused | None]:
    """The events up to the first that cannot be read or that the projection fails on, and what
    they do."""
    logged: list[_Logged] = []
    rows: Rows = {}
    for row in log:
        if row.event is None or row.payload is None or row.age is None:
            continue
        try:
            event = event_of(info, row.payload)
            project(event, record, rows)
        except Exception as error:
            return logged, rows, _Refused(row.event, row.age, error)
        logged.append(_Logged(row.event, event, row.age))
    return logged, rows, None


def _one_by_one(
    record: ProjectionRecord, dialect: Dialect, logged: Sequence[_Logged], at: Place
) -> Generator[Command, Reply, tuple[int, _Failure | None]]:
    """How many events were applied, each in a transaction, and why no more."""
    for done, one in enumerate(logged):
        rows: Rows = {}
        project(one.event, record, rows)
        failure = yield from _write(record, dialect, rows, at, one.place)
        if failure is not None:
            return done, failure
        at = one.place
    return len(logged), None


def _write(
    record: ProjectionRecord, dialect: Dialect, rows: Rows, before: Place, after: Place
) -> Generator[Command, Reply, _Failure | None]:
    """The rows and the consumer's new place, in one transaction. The place comes first: a worker
    that is too late waits for no row of the read model."""
    try:
        writes = [dialect.write(statement) for statement in plan_upserts(tuple(rows.values()))]
    except UsageError as wrong:
        return _Failure("refused", wrong)
    moving = dialect.move_consumer(record.name, before, after)
    reply = yield CommitBatch((dialect.begin(REPEATABLE_READ), moving, *writes, dialect.commit()))
    match reply:
        case Ran():
            return None
        case ConnectionLost(error=error):
            return _Failure("failed", error)  # the next pass reads whether it committed
        case StatementFailed(error=error):
            yield Rollback((dialect.rollback(),))
            if error.sqlstate in _CONFLICTS or (error.sqlstate == "23502" and reply.at == 1):
                return _Failure("moved", error)
            if passes(error):
                return _Failure("failed", error)
            return _Failure("unplaced" if reply.at <= 1 else "refused", error)
        case _:
            raise AssertionError("a pass has no deadline")
