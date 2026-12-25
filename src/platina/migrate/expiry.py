"""Removing run IDs that nobody will ask for again, and old events (design 4.6, 8.4; spikes 0013
and 0014)."""

from datetime import UTC, datetime, timedelta
from typing import Final, cast

from platina.core.errors import UsageError
from platina.drivers.errors import database_error
from platina.drivers.interface import Completed, Session
from platina.migrate._session import session_for
from platina.sql.dialects.postgresql.internal import (
    Expiry,
    expire_automatic,
    expire_keys,
    expire_logged,
)

_SHORTEST: Final = timedelta(days=1)


def expire_runs(dsn: str, /, *, older_than: timedelta) -> int:
    """Delete the run IDs and stored results of runs older than ``older_than`` and return how many
    runs that were. After it, a request that repeats an expired idempotency key runs again, so
    ``older_than`` is longer than any client goes on repeating one. The IDs of jobs stay: they
    end with their jobs (#32). Runs are not held up; it can run at any time, and again after it
    was stopped."""
    command = "platina expire-runs"
    if older_than < _SHORTEST:
        raise UsageError(
            "run IDs are kept for at least a day",
            usecase=command,
            hint="an ID that is deleted while its run may still be repeated lets it run twice",
        )
    before = _ago(older_than)
    return _expire(dsn, command, expire_automatic(before), expire_keys(before))


def expire_events(dsn: str, /, *, older_than: timedelta) -> int:
    """Delete the events stored longer than ``older_than`` ago and return how many that were.
    What a projection made of them stays. Runs are not held up; it can run at any time, and again
    after it was stopped."""
    command = "platina expire-events"
    if older_than < _SHORTEST:
        raise UsageError(
            "events are kept for at least a day",
            usecase=command,
            hint="a deleted event is gone for every consumer that has not read it",
        )
    return _expire(dsn, command, expire_logged(_ago(older_than)))


def _ago(age: timedelta) -> datetime:
    """Not before the epoch: nothing is older, and the calendar has a beginning."""
    now = datetime.now(UTC)
    return now - min(age, now - datetime(1970, 1, 1, tzinfo=UTC))


def _expire(dsn: str, command: str, *kinds: Expiry) -> int:
    with session_for(command, dsn) as session:
        return sum(delete_batches(session, one, command) for one in kinds)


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
