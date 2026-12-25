"""The database's part of the job pipeline (design 4.10, 8.4; ADR-0021).

:func:`hand_out` makes jobs of events, :func:`take_jobs` leases some that are due, and
:func:`settle` writes down how one ended. Each is a short transaction of its own, never
SERIALIZABLE, and none is open while a handler or a use case runs. That a job is done says its run ID:
the run of a use case claims it (``run_usecase`` with a ``job`` ID), and :func:`complete` does
for a handler that returned none. So two workers that hold one job, because a lease ended too
early, cannot both finish it.
"""

from collections.abc import Generator, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Literal

from platina.core.engine.commands import (
    Command,
    CommitBatch,
    ConnectionLost,
    Ran,
    Reply,
    Rollback,
    Sleep,
    StatementFailed,
)
from platina.core.engine.dialect import CompiledSQL, Dialect, Job
from platina.core.engine.passes import Consumer, Pass, age_of, ahead, passes, stopped, unread
from platina.core.engine.run import RunId
from platina.core.errors import (
    DatabaseError,
    OutcomeUnknown,
    PlatinaError,
    RetryExhausted,
    RunTimeout,
)
from platina.core.plan.processes import ProcessRecord
from platina.core.plan.retrying import DomainError, RetryLater

BATCH: Final = 1000
"""How many events a pass looks at."""
_TRIES: Final = 4
"""How often it is tried to write down how a job ended, before its lease has to end."""
_FIRST: Final = timedelta(seconds=1)
_LONGEST: Final = timedelta(minutes=5)


# --------------------------------------------------------------------------- events to jobs


THEN: Final = Consumer("the worker for the jobs of `then`", None, None)


def handler_of(record: ProcessRecord, /) -> Consumer:
    return Consumer(f"the handler {record.name}", None, record.location)


def hand_out(
    record: ProcessRecord, events: Sequence[str], dialect: Dialect, /
) -> Generator[Command, Reply, Pass]:
    """Make jobs of the next events of the types ``events``, in their order. One statement reads
    them, inserts the jobs and moves the reader, so an event becomes one job, or none yet."""
    who = handler_of(record)
    reply = yield CommitBatch(dialect.hand_out(record.name, events, BATCH))
    if not isinstance(reply, Ran):
        if isinstance(reply, StatementFailed):
            yield Rollback((dialect.rollback(),))
            if reply.error.sqlstate in ("40001", "40P01"):
                return Pass("moved")
        return unread(who, reply, "no jobs can be made of its events")
    rows = reply.results[1].rows
    if isinstance(rows, DatabaseError):
        return Pass("stopped", error=stopped(who, rows, "the new jobs cannot be counted"))
    found = dialect.handed_out(rows[0])
    held = age_of(found.held)
    if found.ahead is not None:
        return Pass("stopped", held=held, error=ahead(who, found.ahead))
    if not found.seen:
        return Pass("idle", lag=held, held=held)
    if not found.moved:
        return Pass("moved", held=held)
    lag = held if found.more is None else age_of(found.more)
    return Pass("applied", found.added, more=found.more is not None, lag=lag, held=held)


# --------------------------------------------------------------------------- taking and ending


@dataclass(frozen=True, slots=True)
class Taken:
    """The jobs a worker holds now, or why it could not get any."""

    jobs: tuple[Job, ...] = ()
    error: PlatinaError | None = None
    """A ``ConsumerStopped`` when it is not ``passing``."""
    more: bool = False
    """Whether to look again at once: jobs that had to wait stood in front, and were put aside."""
    passing: bool = True
    """Whether the same may succeed later."""


def take_jobs(
    who: Consumer,
    handlers: Sequence[str],
    limit: int,
    lease: timedelta,
    dialect: Dialect,
    /,
    *,
    keyed: bool,
) -> Generator[Command, Reply, Taken]:
    """Take up to ``limit`` jobs, in the order they are to be done. Not cancelled in between: jobs
    that were taken and never seen would wait for the end of their lease."""
    reply = yield CommitBatch(dialect.take_jobs(handlers, limit, lease, keyed=keyed))
    match reply:
        case Ran(results):
            *before, taken, _ = results
            if isinstance(taken.rows, DatabaseError):
                return _not_taken(who, taken.rows)
            aside = any(one.rows for one in before)
            return Taken(tuple(sorted(dialect.taken_job(row) for row in taken.rows)), more=aside)
        case StatementFailed(error=error):
            yield Rollback((dialect.rollback(),))
            return Taken(error=error) if passes(error) else _not_taken(who, error)
        case ConnectionLost(error=error):
            return Taken(error=error)
        case _:
            raise AssertionError("a worker has no deadline")


def _not_taken(who: Consumer, error: DatabaseError) -> Taken:
    what = "its jobs in platina_internal.job cannot be taken"
    return Taken(error=stopped(who, error, what), passing=False)


type Ending = Literal["done", "later", "dead"]


@dataclass(frozen=True, slots=True)
class Ended:
    """How an attempt at a job ended. ``done``: its run committed, now or by another worker.
    ``later``: it is tried again after ``wait``. ``dead``: it is set aside with ``error``."""

    ending: Ending
    error: Exception | None = None
    wait: timedelta = timedelta(0)
    counts: bool = True
    """Whether a job that is tried again uses up one of its attempts: not when the database is to
    blame."""


DONE: Final = Ended("done")


def settle(job: Job, ended: Ended | None, dialect: Dialect, /) -> Generator[Command, Reply, bool]:
    """Write down how an attempt ended, or give the job back (``None``). ``False`` when the
    database could not be told: then the job is due again when its lease ends."""
    statements: tuple[CompiledSQL, ...]
    match ended:
        case None:
            statements = (dialect.release_job(job),)
        case Ended("done"):
            statements = dialect.end_job(job)
        case Ended("later", error, wait, counts):
            statements = (dialect.postpone_job(job, wait, _text(error), counts=counts),)
        case Ended(error=error):
            statements = (dialect.bury_job(job, _text(error)),)
    return (yield from _written((dialect.begin_internal(), *statements, dialect.commit()), dialect))


def complete(job: Job, dialect: Dialect, /) -> Generator[Command, Reply, bool]:
    """End a job whose handler asked for no use case: its run ID is claimed all the same, so that
    another worker that holds the job runs none either."""
    claim = dialect.claim(RunId(job.id, "job").stored)
    batch = (dialect.begin_internal(), claim, *dialect.end_job(job), dialect.commit())
    return (yield from _written(batch, dialect)) or (yield from settle(job, DONE, dialect))


def _written(
    statements: tuple[CompiledSQL, ...], dialect: Dialect
) -> Generator[Command, Reply, bool]:
    for attempt in range(_TRIES):
        if attempt:
            yield Sleep(0.1 * 2**attempt)
        reply = yield CommitBatch(statements)
        if isinstance(reply, Ran):
            return True
        if isinstance(reply, StatementFailed):
            yield Rollback((dialect.rollback(),))
            if not passes(reply.error):
                return False
    return False


# --------------------------------------------------------------------------- after a failure


def judge(error: Exception, job: Job, handler: RetryLater | None, jitter: float, /) -> Ended:
    """What becomes of ``job`` after ``error``. ``handler`` is what the handler says about its own
    failures, and ``None`` when the use case raised it.

    What the database could not do is tried again for as long as it takes, and uses up none of the
    attempts that a ``RetryLater`` allows. A use case is a pure
    function, so its own error comes again with the same rows: it ends the job, unless its class
    says ``retry_later``. A handler talks to a service that may be away for a while: what it
    raises is tried again within its ``retry``."""
    wait: timedelta | None
    if isinstance(error, (RetryExhausted, RunTimeout, OutcomeUnknown)) or (
        isinstance(error, DatabaseError) and passes(error)
    ):
        factor: int = 2 ** min(job.attempt - 1, 20)
        wait, counts = min(_FIRST * factor, _LONGEST), False
    else:
        policy = handler
        if isinstance(error, DomainError):
            policy = type(error).__platina_retry__
        elif isinstance(error, PlatinaError):
            policy = None
        since = timedelta(seconds=job.failing)
        wait, counts = None if policy is None else policy.wait(job.failures + 1, since), True
    if wait is None:
        return Ended("dead", error)
    return Ended("later", error, wait * (1 - 0.1 * jitter), counts)


_LONGEST_TEXT: Final = 2000


def _text(error: Exception | None) -> str:
    """What the job table says about it. ``args[0]`` of a Platina error is its headline."""
    if error is None:
        return ""
    said = error.args[0] if isinstance(error, PlatinaError) else error
    text = f"{type(error).__name__}: {said}"[:_LONGEST_TEXT]
    return text.replace("\x00", "").encode(errors="replace").decode()
