"""Removing run IDs that nobody will ask for again, and old events (design 4.6, 8.4; spikes 0013
and 0014)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Final, cast

from platina.core.engine.dialect import CompiledSQL
from platina.core.errors import UsageError
from platina.drivers.errors import database_error
from platina.drivers.interface import Completed, Session
from platina.migrate._session import session_for
from platina.sql.dialects.postgresql.internal import (
    Expiry,
    expire_automatic,
    expire_done,
    expire_keys,
    expire_logged,
)

_SHORTEST: Final = timedelta(days=1)


def expire_runs(dsn: str, /, *, older_than: timedelta) -> int:
    """Delete the run IDs and stored results of runs older than ``older_than`` and return how many
    runs that were. After it, a request that repeats an expired idempotency key runs again, so
    ``older_than`` is longer than any client goes on repeating one. The IDs of jobs stay: they
    go with their jobs (:func:`expire_jobs`). Runs are not held up; it can run at any time, and again after it
    was stopped."""
    command = "platina expire-runs"
    if older_than < _SHORTEST:
        raise UsageError(
            "run IDs are kept for at least a day",
            usecase=command,
            hint="an ID that is deleted while its run may still be repeated lets it run twice",
        )
    return _expire(dsn, command, older_than, expire_automatic, expire_keys)


def expire_events(dsn: str, /, *, older_than: timedelta) -> int:
    """Delete the events stored longer than ``older_than`` ago that every consumer has applied,
    and return how many that were. A consumer that stopped, or that no worker runs any more, keeps
    the events after its place; ``platina consumers list`` shows it.
    What a projection made of them stays. Runs are not held up; it can run at any time, and again
    after it was stopped."""
    command = "platina expire-events"
    if older_than < _SHORTEST:
        raise UsageError(
            "events are kept for at least a day",
            usecase=command,
            hint="a deleted event is gone for a consumer that is declared later",
        )
    return _expire(dsn, command, older_than, expire_logged)


def expire_jobs(dsn: str, /, *, older_than: timedelta) -> int:
    """Delete the jobs that were done longer than ``older_than`` ago, with their run IDs, and return
    how many that were. A job that waits or was set aside stays. Workers are not held up; it can
    run at any time, and again after it was stopped."""
    command = "platina expire-jobs"
    if older_than < _SHORTEST:
        raise UsageError(
            "jobs are kept for at least a day after they were done",
            usecase=command,
            hint="a worker that lost its job may still hold it, and the run ID stops it",
        )
    return _expire(dsn, command, older_than, expire_done)


def _expire(dsn: str, command: str, age: timedelta, *kinds: Callable[[datetime], Expiry]) -> int:
    with session_for(command, dsn) as session:
        before = _ago(session, command, age)
        return sum(delete_batches(session, kind(before), command) for kind in kinds)


def _ago(session: Session, command: str, age: timedelta) -> datetime:
    """By the clock of the database, which wrote the times. Not before the epoch: nothing is older,
    and the calendar has a beginning."""
    reply = session.pipeline((CompiledSQL("SELECT clock_timestamp()"),))
    if not isinstance(reply, Completed):
        raise database_error(reply.fault, usecase=command)
    ((now,),) = cast("tuple[tuple[datetime]]", reply.results[0].rows)
    return now - min(age, now - datetime(1970, 1, 1, tzinfo=UTC))


def delete_batches(session: Session, expiry: Expiry, command: str, /) -> int:
    """Run the batches of ``expiry``, each from where the one before ended, and return how many rows
    they deleted."""
    total, after = 0, expiry.start
    while True:
        reply = session.pipeline(expiry.batch(after))
        if not isinstance(reply, Completed):
            raise database_error(reply.fault, usecase=command)
        rows = cast("tuple[tuple[int, int, *tuple[object, ...]], ...]", reply.results[1].rows)
        if not rows:
            return total
        ((expired, deleted, *position),) = rows
        total += deleted
        after = tuple(position)
        if not expired:
            return total
