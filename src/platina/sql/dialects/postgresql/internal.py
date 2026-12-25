"""The DDL of Platina's own tables, as numbered steps in SQL (ADR-0009).

They live in the schema ``platina_internal``. Each step runs once: it looks at the version the
database has, and raises it with its own change. So the whole script can be run again at any time,
by :func:`platina.migrate.apply_internal_schema`, by a user's own migration or by ``psql``.

A released step is never changed. A later one keeps the release before it working (a new table, a
new column with a default); what no supported release uses any more goes in a step after that. So a
database may be ahead of the library while a deploy rolls through.
"""

from typing import Final

from platina.core.errors import UsageError

INTERNAL: Final = "platina_internal"
"""Not a likely role name: PostgreSQL's default ``search_path`` starts with the schema named like
the role, and Alembic would then propose to drop the tables (ADR-0009)."""

_LOCK: Final = 7_345_620_917_884_061
"""The advisory lock two deploys that apply the steps at once meet at."""

_BOOTSTRAP: Final = f"""\
DO $platina$ BEGIN
  IF to_regnamespace('{INTERNAL}') IS NULL THEN
    CREATE SCHEMA {INTERNAL};
  END IF;
  IF to_regclass('{INTERNAL}.schema_version') IS NULL THEN
    CREATE TABLE {INTERNAL}.schema_version (
      only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
      version integer NOT NULL
    );
    INSERT INTO {INTERNAL}.schema_version (version) VALUES (0);
  END IF;
END $platina$"""

_STEPS: Final = (
    # 1 (#63). The key is compared byte by byte, so that a range of it is a span of time: a uuid7
    # begins with its time, and the other kinds with `job:` or `key:`, after every hexadecimal digit.
    # Neither table is partitioned (spike 0013).
    f"""\
    CREATE TABLE {INTERNAL}.run_claim (
      id text COLLATE "C" PRIMARY KEY
    );
    CREATE TABLE {INTERNAL}.run_result (
      id text COLLATE "C" PRIMARY KEY,
      fingerprint bytea NOT NULL,
      result jsonb NOT NULL,
      xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
      stored_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX run_result_stored_at ON {INTERNAL}.run_result (stored_at);""",
)

VERSION: Final = len(_STEPS)
"""The version this release of Platina ships."""

BEGIN: Final = "BEGIN ISOLATION LEVEL READ COMMITTED"
"""Whatever the database's default is: a transaction that waited for the lock has to see what the
one before it did."""

READ_VERSION: Final = f"SELECT version FROM {INTERNAL}.schema_version"


def internal_schema(version: int = VERSION, /) -> tuple[str, ...]:
    """The statements that bring a database to ``version``, to run in one transaction. They
    change nothing in a database that has it or a later one. Several transactions may run them at
    once when they are READ COMMITTED; at a higher level all but one of them may fail."""
    if not 0 < version <= VERSION:
        raise UsageError(f"the internal schema has the versions 1 to {VERSION}, not {version}")
    return (
        f"SELECT pg_advisory_xact_lock({_LOCK})",
        _BOOTSTRAP,
        *(_step(number, body) for number, body in enumerate(_STEPS[:version], start=1)),
    )


def _step(number: int, body: str) -> str:
    return f"""\
DO $platina$ BEGIN
  IF ({READ_VERSION}) < {number} THEN
{body}
    UPDATE {INTERNAL}.schema_version SET version = {number};
  END IF;
END $platina$"""


def grants(role: str, /) -> tuple[str, ...]:
    """What the role an application connects as needs: to run use cases, and to remove expired
    run IDs."""
    # Not ``quoted()``, which writes for the driver: ``print`` hands this text to ``psql``.
    name = '"' + role.replace('"', '""') + '"'
    return (
        f"GRANT USAGE ON SCHEMA {INTERNAL} TO {name}",
        f"GRANT SELECT, INSERT, DELETE ON {INTERNAL}.run_claim, {INTERNAL}.run_result TO {name}",
        f"GRANT SELECT ON {INTERNAL}.schema_version TO {name}",
    )
