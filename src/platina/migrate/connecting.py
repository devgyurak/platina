"""One connection for the schema tooling, opened from the conninfo the rest of Platina takes."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError

from platina.core.errors import DatabaseError


@contextmanager
def connected(dsn: str, /) -> Generator[sa.Connection]:
    """Every form libpq reads works (``""`` for its environment variables), which a SQLAlchemy
    URL does not offer. Ends with a rollback; whoever wants to keep something commits."""
    engine = sa.create_engine("postgresql+psycopg://", poolclass=sa.NullPool)

    def connect(dialect: object, record: object, args: list[Any], options: object) -> None:
        args[:] = [dsn]

    event.listen(engine, "do_connect", connect)
    try:
        with engine.connect() as connection:
            yield connection
    except DBAPIError as error:
        # The driver's own message: SQLAlchemy's adds the statement and a link.
        sqlstate: str | None = getattr(error.orig, "sqlstate", None)
        raise DatabaseError(str(error.orig), sqlstate=sqlstate) from error
