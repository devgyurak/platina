"""Removing run IDs that nobody will ask for again (design 4.6, spike 0013)."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

from platina.core.engine.dialect import CompiledSQL
from platina.core.errors import UsageError
from platina.drivers.errors import database_error
from platina.drivers.interface import Completed, Session
from platina.migrate._session import session_for
from platina.sql.dialects.postgresql.internal import BATCH, expire_automatic, expire_keys

_USECASE: Final = "platina expire-runs"
_SHORTEST: Final = timedelta(days=1)


def expire_runs(dsn: str, /, *, older_than: timedelta) -> int:
    """Delete the run IDs and stored results of runs older than ``older_than`` and return how many
    runs that were. After it, a request that repeats an expired idempotency key runs again, so
    ``older_than`` is longer than any client goes on repeating one. The IDs of jobs stay: they
    end with their jobs (#32). Runs are not held up; it can run at any time, and again after it
    was stopped."""
    if older_than < _SHORTEST:
        raise UsageError(
            "run IDs are kept for at least a day",
            usecase=_USECASE,
            hint="an ID that is deleted while its run may still be repeated lets it run twice",
        )
    before = _ago(older_than)
    with session_for(_USECASE, dsn) as session:
        return sum(
            _all_batches(session, statements)
            for statements in (expire_automatic(before), expire_keys(before))
        )


def _ago(age: timedelta) -> datetime:
    """Not before the epoch: nothing is older, and the calendar has a beginning."""
    now = datetime.now(UTC)
    return now - min(age, now - datetime(1970, 1, 1, tzinfo=UTC))


def _all_batches(session: Session, statements: Sequence[CompiledSQL]) -> int:
    total = 0
    while True:
        reply = session.pipeline(statements)
        if not isinstance(reply, Completed):
            raise database_error(reply.fault, usecase=_USECASE)
        deleted = int(reply.results[1].status.rpartition(" ")[2])
        total += deleted
        if deleted < BATCH:
            return total
