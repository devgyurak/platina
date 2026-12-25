"""The connection of one command on the internal tables."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Final

from platina.core.errors import UsageError
from platina.drivers.errors import database_error
from platina.drivers.interface import Session, SessionUnavailable
from platina.drivers.psycopg import SyncPsycopgDriver, is_dsn

_WAIT: Final = 10.0
"""Seconds. Somebody waits for a command, or a deploy does: long enough for a database that just
starts, and not the half minute that a run may wait."""


@contextmanager
def session_for(command: str, dsn: str, /) -> Generator[Session]:
    """``command`` is what an error says it was for."""
    if not is_dsn(dsn):  # what was given may hold a password, so no message repeats it
        raise UsageError(
            "the database is not a connection string that libpq can read",
            usecase=command,
            hint="`postgresql://user@host/database`, or `host=... dbname=... user=...`",
        )
    try:
        with SyncPsycopgDriver(dsn, timeout=_WAIT) as driver, driver.session() as session:
            yield session
    except SessionUnavailable as error:
        raise database_error(error.fault, usecase=command) from error
