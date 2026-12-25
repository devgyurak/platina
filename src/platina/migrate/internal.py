"""Creating and upgrading Platina's own tables (ADR-0009): needs no SQLAlchemy, so a core-only
install can do it. Nothing here runs at startup."""

from collections.abc import Sequence

from platina.core.engine.dialect import CompiledSQL
from platina.core.errors import DatabaseError
from platina.drivers.errors import database_error
from platina.drivers.interface import Completed
from platina.migrate._session import session_for
from platina.sql.dialects.postgresql.internal import (
    BEGIN,
    READ_VERSION,
    VERSION,
    grants,
    internal_schema,
)

_USECASE = "platina internal-schema"


def apply_internal_schema(
    dsn: str, /, *, version: int = VERSION, grant_to: str | None = None
) -> int:
    """Bring the internal tables of the database to ``version`` and return the version it has
    now: a later one if a newer release was here before. ``grant_to`` is the role the application
    connects as, when it is not the one that runs this."""
    statements = (*internal_schema(version), *(grants(grant_to) if grant_to is not None else ()))
    return _version_after(dsn, (BEGIN, *statements, "COMMIT", READ_VERSION))


def internal_schema_version(dsn: str, /) -> int | None:
    """The version the database has; ``None`` without the internal tables."""
    try:
        return _version_after(dsn, (READ_VERSION,))
    except DatabaseError as error:
        if error.sqlstate == "42P01":
            return None
        raise


def _version_after(dsn: str, statements: Sequence[str]) -> int:
    with session_for(_USECASE, dsn) as session:
        # The driver reads ``%%`` as ``%`` in every statement; these are the text PostgreSQL gets.
        reply = session.pipeline([CompiledSQL(sql.replace("%", "%%")) for sql in statements])
    if not isinstance(reply, Completed):
        raise database_error(reply.fault, usecase=_USECASE)
    match reply.results[-1].rows:
        case ((int(version),),):
            return version
        case _:
            raise DatabaseError(
                "platina_internal.schema_version does not hold the version",
                sqlstate=None,
                usecase=_USECASE,
                hint="it has one row, which only `platina internal-schema apply` writes",
            )
