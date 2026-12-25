"""The DDL of Platina's own tables, as numbered steps in SQL (ADR-0009).

They live in the schema ``platina_internal``. Each step runs once: it looks at the version the
database has, and raises it with its own change. So the whole script can be run again at any time,
by :func:`platina.migrate.apply_internal_schema`, by a user's own migration or by ``psql``.

A released step is never changed. A later one keeps the release before it working (a new table, a
new column with a default); what no supported release uses any more goes in a step after that. So a
database may be ahead of the library while a deploy rolls through.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from platina.core.engine.dialect import CompiledSQL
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
    # 2 (#23). Read in the order of its key, only below the oldest transaction still open (design
    # 8.4), and not partitioned (spike 0014).
    f"""\
    CREATE TABLE {INTERNAL}.event_log (
      xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
      seq bigint NOT NULL GENERATED ALWAYS AS IDENTITY,
      type text NOT NULL,
      aggregate text NOT NULL,
      aggregate_id text NOT NULL,
      aggregate_version bigint NOT NULL,
      position integer NOT NULL,
      payload jsonb NOT NULL,
      stored_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (xid, seq)
    );""",
    # 3 (#31). The last event each consumer has applied (ADR-0020).
    f"""\
    CREATE TABLE {INTERNAL}.consumer (
      name text COLLATE "C" PRIMARY KEY,
      xid xid8 NOT NULL,
      seq bigint NOT NULL,
      moved_at timestamptz NOT NULL DEFAULT now()
    );""",
    # 4 (#32). What `then` and the `@process` handlers have to do (ADR-0021, spike 0017).
    f"""\
    CREATE TABLE {INTERNAL}.job (
      seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      id uuid NOT NULL DEFAULT gen_random_uuid(),
      handler text COLLATE "C" NOT NULL,
      type text,
      key text COLLATE "C",
      payload jsonb NOT NULL,
      stored_at timestamptz NOT NULL DEFAULT now(),
      due_at timestamptz NOT NULL DEFAULT now(),
      attempts integer NOT NULL DEFAULT 0,
      failures integer NOT NULL DEFAULT 0,
      failed_at timestamptz,
      dead_at timestamptz,
      done_at timestamptz,
      error text,
      history jsonb NOT NULL DEFAULT '[]'
    );
    CREATE INDEX job_due ON {INTERNAL}.job (handler, due_at, seq)
      WHERE done_at IS NULL AND dead_at IS NULL;
    CREATE INDEX job_order ON {INTERNAL}.job (handler, key, seq)
      WHERE done_at IS NULL AND key IS NOT NULL;
    CREATE INDEX job_done ON {INTERNAL}.job (done_at) WHERE done_at IS NOT NULL;""",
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
    """What the role an application connects as needs: to run use cases, consumers and jobs, and to
    remove what has expired."""
    # Not ``quoted()``, which writes for the driver: ``print`` hands this text to ``psql``.
    name = '"' + role.replace('"', '""') + '"'
    return (
        f"GRANT USAGE ON SCHEMA {INTERNAL} TO {name}",
        f"GRANT SELECT, INSERT, DELETE ON {INTERNAL}.run_claim, {INTERNAL}.run_result, "
        f"{INTERNAL}.event_log TO {name}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {INTERNAL}.consumer, {INTERNAL}.job TO {name}",
        f"GRANT SELECT ON {INTERNAL}.schema_version TO {name}",
    )


# --------------------------------------------------------------------------- expired rows

BATCH: Final = 10_000
"""How many rows one transaction of a cleanup looks at (spikes 0013, 0014). The rows are deleted by
``ctid``: for ``id IN (SELECT id ... LIMIT n)`` PostgreSQL reads the whole table each time."""

# READ COMMITTED whatever the database's default is: a SERIALIZABLE delete reads the tables, and
# would conflict with every run (design 8.3).
_BEGIN: Final = CompiledSQL("BEGIN ISOLATION LEVEL READ COMMITTED")
_COMMIT: Final = CompiledSQL("COMMIT")
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


type Batch = tuple[CompiledSQL, CompiledSQL, CompiledSQL]
"""A transaction. The second statement deletes, and returns one row, or none when nothing is left:
how many expired rows it found, how many of them it deleted (another cleanup may have been faster),
and the key it came to. The next batch starts there: from the beginning it would pass every row
deleted so far, and visit each again while an older snapshot is open (spike 0014)."""


@dataclass(frozen=True, slots=True)
class Expiry:
    """What a cleanup walks through: the batch after a key, and the key before every other."""

    batch: Callable[[tuple[object, ...]], Batch]
    start: tuple[object, ...]


def expire_automatic(before: datetime, /) -> Expiry:
    """The automatic IDs made before ``before``. They are uuid7s, which begin with the milliseconds
    of their time; the other kinds begin with a letter after ``f``."""
    ms = f"{(before - _EPOCH) // timedelta(milliseconds=1):012x}"
    text = (
        f"WITH batch AS MATERIALIZED (SELECT ctid, id FROM {INTERNAL}.run_claim "
        f"WHERE id > %s AND id < %s ORDER BY id LIMIT {BATCH}), "
        f"gone AS (DELETE FROM {INTERNAL}.run_claim WHERE ctid = ANY (ARRAY(SELECT ctid "
        "FROM batch)) RETURNING 1) "
        "SELECT count(*), (SELECT count(*) FROM gone), max(id) FROM batch HAVING count(*) > 0"
    )
    bound = f"{ms[:8]}-{ms[8:]}"
    return Expiry(lambda after: (_BEGIN, CompiledSQL(text, (*after, bound)), _COMMIT), ("",))


def expire_keys(before: datetime, /) -> Expiry:
    """The callers' keys whose run ended before ``before``: the claim and its result go together,
    so that a key is never without the one or the other."""
    text = (
        f"WITH batch AS MATERIALIZED (SELECT ctid, stored_at FROM {INTERNAL}.run_result "
        f"WHERE stored_at >= %s AND stored_at < %s ORDER BY stored_at LIMIT {BATCH}), "
        f"expired AS (DELETE FROM {INTERNAL}.run_result WHERE ctid = ANY (ARRAY(SELECT ctid "
        "FROM batch)) RETURNING id), "
        f"gone AS (DELETE FROM {INTERNAL}.run_claim WHERE id = ANY (ARRAY(SELECT id "
        "FROM expired)) RETURNING 1) "
        "SELECT count(*), (SELECT count(*) FROM gone), max(stored_at) FROM batch "
        "HAVING count(*) > 0"
    )
    return Expiry(lambda after: (_BEGIN, CompiledSQL(text, (*after, before)), _COMMIT), (_EPOCH,))


def expire_logged(before: datetime, /) -> Expiry:
    """The events stored before ``before`` that every consumer has applied, the oldest
    transactions first. The key is almost the order of time, so the first batch without an expired
    event is the last (spike 0014)."""
    text = (
        f"WITH behind AS (SELECT xid, seq FROM {INTERNAL}.consumer ORDER BY xid, seq LIMIT 1), "
        "batch AS MATERIALIZED (SELECT ctid, xid, seq, stored_at < %s AND coalesce((xid, seq) <= "
        "((SELECT xid FROM behind), (SELECT seq FROM behind)), true) AS expired "
        f"FROM {INTERNAL}.event_log WHERE (xid, seq) > (%s::text::xid8, %s::bigint) "
        f"ORDER BY xid, seq LIMIT {BATCH}), "
        f"gone AS (DELETE FROM {INTERNAL}.event_log WHERE ctid = ANY (ARRAY(SELECT ctid "
        "FROM batch WHERE expired)) RETURNING 1), "
        "last AS (SELECT xid, seq FROM batch ORDER BY xid DESC, seq DESC LIMIT 1) "
        "SELECT (SELECT count(*) FROM batch WHERE expired), (SELECT count(*) FROM gone), "
        "last.xid::text, last.seq FROM last"
    )
    return Expiry(lambda after: (_BEGIN, CompiledSQL(text, (before, *after)), _COMMIT), ("0", 0))


def expire_done(before: datetime, /) -> Expiry:
    """The jobs that were done before ``before``, each with its run ID. The ID may go only now: as
    long as a worker could still hold the job, it keeps the job from running twice."""
    text = (
        f"WITH batch AS MATERIALIZED (SELECT ctid, done_at FROM {INTERNAL}.job "
        f"WHERE done_at >= %s AND done_at < %s ORDER BY done_at LIMIT {BATCH}), "
        f"expired AS (DELETE FROM {INTERNAL}.job WHERE ctid = ANY (ARRAY(SELECT ctid "
        "FROM batch)) RETURNING id), "
        f"gone AS (DELETE FROM {INTERNAL}.run_claim WHERE id = ANY (ARRAY(SELECT 'job:' || id "
        "FROM expired)) RETURNING 1) "
        "SELECT count(*), (SELECT count(*) FROM expired), max(done_at) FROM batch "
        "HAVING count(*) > 0"
    )
    return Expiry(lambda after: (_BEGIN, CompiledSQL(text, (*after, before)), _COMMIT), (_EPOCH,))


# --------------------------------------------------------------------------- the consumers

LIST_CONSUMERS: Final = (
    f"SELECT c.name, (SELECT count(*) FROM {INTERNAL}.event_log "
    "WHERE (xid, seq) > (c.xid, c.seq)), "
    f"(SELECT extract(epoch FROM clock_timestamp() - stored_at)::float8 FROM {INTERNAL}.event_log "
    "WHERE (xid, seq) > (c.xid, c.seq) ORDER BY xid, seq LIMIT 1) "
    f"FROM {INTERNAL}.consumer AS c ORDER BY c.name"
)

FORGET_CONSUMER: Final = f"DELETE FROM {INTERNAL}.consumer WHERE name = %s RETURNING name"

LAST_EVENT: Final = (
    f"SELECT xid::text FROM {INTERNAL}.event_log ORDER BY xid DESC, seq DESC LIMIT 1"
)

SKIP_EVENTS: Final = (
    f"INSERT INTO {INTERNAL}.consumer (name, xid, seq) SELECT %s, "
    "(pg_snapshot_xmin(pg_current_snapshot())::text::numeric - 1)::text::xid8, "
    "9223372036854775807 WHERE %s::text::xid8 < pg_snapshot_xmin(pg_current_snapshot()) "
    "ON CONFLICT (name) DO UPDATE SET xid = EXCLUDED.xid, seq = EXCLUDED.seq, moved_at = now() "
    "RETURNING 1"
)
"""Before the oldest open transaction: its events are read when it has ended. Nothing, and no row,
while that one began before the transaction of the event to skip."""
