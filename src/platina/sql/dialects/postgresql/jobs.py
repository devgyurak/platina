"""The SQL of the job pipeline (design 8.4, ADR-0021). No statement here runs in a SERIALIZABLE
transaction but :func:`add_jobs`, which reads nothing."""

from collections.abc import Sequence
from datetime import timedelta
from typing import Final, cast

from platina.core.engine.dialect import CompiledSQL, HandedOut, Job, NewJob
from platina.core.planner.events import UNORDERED
from platina.sql.dialects.postgresql.internal import INTERNAL

_JOB: Final = f"{INTERNAL}.job"
_LOG: Final = f"{INTERNAL}.event_log"
_OPEN: Final = "done_at IS NULL"

BEGIN: Final = CompiledSQL("BEGIN ISOLATION LEVEL READ COMMITTED")


def add_jobs(jobs: Sequence[NewJob], /) -> CompiledSQL:
    return CompiledSQL(
        f"INSERT INTO {_JOB} (handler, payload) SELECT j.handler, j.payload::jsonb "
        "FROM unnest(%s::text[], %s::text[]) WITH ORDINALITY AS j (handler, payload, n) "
        "ORDER BY j.n",
        ([one.handler for one in jobs], [one.payload for one in jobs]),
    )


def hand_out(handler: str, events: Sequence[str], limit: int, /) -> CompiledSQL:
    """The events are read as :meth:`PostgresCompiler.read_log` does. The place is moved only from
    where the snapshot has it: a worker that waited for another one's update finds another place,
    moves nothing, and adds nothing."""
    oldest = "pg_snapshot_xmin(pg_current_snapshot())"
    place = "((SELECT xid FROM at), (SELECT seq FROM at))"
    upto = "((SELECT xid FROM upto), (SELECT seq FROM upto))"
    age = "extract(epoch FROM clock_timestamp() - stored_at)::float8"
    return CompiledSQL(
        f"WITH found AS (SELECT xid, seq FROM {INTERNAL}.consumer WHERE name = %s), "
        "at AS (SELECT coalesce((SELECT xid FROM found), '0'::xid8) AS xid, "
        "coalesce((SELECT seq FROM found), 0) AS seq), "
        "batch AS MATERIALIZED (SELECT xid, seq, type, aggregate, aggregate_id, "
        f"aggregate_version, payload FROM {_LOG} WHERE (xid, seq) > {place} AND xid < {oldest} "
        "ORDER BY xid, seq LIMIT %s), "
        "last AS (SELECT xid, seq FROM batch ORDER BY xid DESC, seq DESC LIMIT 1), "
        f"moved AS (INSERT INTO {INTERNAL}.consumer AS c (name, xid, seq) "
        "SELECT %s, xid, seq FROM last ON CONFLICT (name) DO UPDATE SET xid = EXCLUDED.xid, "
        f"seq = EXCLUDED.seq, moved_at = EXCLUDED.moved_at WHERE (c.xid, c.seq) = {place} "
        "RETURNING 1), "
        f"added AS (INSERT INTO {_JOB} (handler, type, key, payload) SELECT %s, type, "
        f"CASE WHEN aggregate_version <> {UNORDERED} THEN aggregate || ':' || aggregate_id END, "
        "payload FROM batch WHERE type = ANY(%s) AND EXISTS (SELECT 1 FROM moved) "
        "ORDER BY xid, seq RETURNING 1), "
        "upto AS (SELECT xid, seq FROM last UNION ALL SELECT xid, seq FROM at "
        "WHERE NOT EXISTS (SELECT 1 FROM last)) "
        f"SELECT CASE WHEN at.xid >= {oldest} THEN at.xid ELSE "
        f"(SELECT xid FROM {_LOG} WHERE xid >= pg_snapshot_xmax(pg_current_snapshot()) "
        "ORDER BY xid LIMIT 1) END::text, "
        "(SELECT count(*) FROM batch), EXISTS (SELECT 1 FROM moved), "
        "(SELECT count(*) FROM added), "
        f"(SELECT {age} FROM {_LOG} WHERE (xid, seq) > {upto} AND xid < {oldest} "
        "ORDER BY xid, seq LIMIT 1), "
        f"(SELECT {age} FROM {_LOG} WHERE xid >= {oldest} ORDER BY xid, seq LIMIT 1) FROM at",
        (handler, limit, handler, handler, list(events)),
    )


def handed_out(row: tuple[object, ...], /) -> HandedOut:
    return HandedOut(*cast("tuple[str | None, int, bool, int, float | None, float | None]", row))


_ORDER: Final = "ORDER BY j.due_at, j.seq"
_FRONT: Final = 200
"""How many due jobs of a handler a take looks at."""
_CROWD: Final = 50
"""How many of them have to wait for another one before they are put aside."""
_ASIDE: Final = "interval '1 hour'"
"""They are woken when their turn comes. This is for those that nobody woke."""


def _due(of: str) -> str:
    return f"{of}.{_OPEN} AND {of}.dead_at IS NULL AND {of}.due_at <= now()"


def _still_due(of: str) -> str:
    """:func:`_due` for a row that is looked up by its key. It is written so that no index but the
    primary key can serve it: with statistics from a time when the queue was empty, PostgreSQL
    takes ``job_due`` for as good, and reads the whole queue for each row (spike 0017)."""
    return f"num_nonnulls({of}.done_at, {of}.dead_at) = 0 AND {of}.due_at + interval '0' <= now()"


def _first(of: str) -> str:
    """The first open job of the key of ``of``, which is an open job itself: so it is the first one
    from ``(handler, key)`` on. Written with ``=``, it could also be found by walking the primary key
    past every done job, and PostgreSQL does that when one key has most of the jobs (spike 0017)."""
    return (
        f"SELECT e.seq FROM {_JOB} AS e WHERE e.{_OPEN} AND e.key IS NOT NULL "
        f"AND (e.handler, e.key) >= ({of}.handler, {of}.key) "
        "ORDER BY e.handler, e.key, e.seq LIMIT 1"
    )


def _front(columns: str, handler: str, limit: str) -> str:
    return (
        f"SELECT {columns} FROM {_JOB} AS j WHERE j.handler = {handler} AND {_due('j')} "
        f"{_ORDER} LIMIT {limit}"
    )


def take_jobs(handlers: Sequence[str], limit: int, lease: timedelta, /) -> CompiledSQL:
    """The lease is ``due_at``: until then nobody else finds the job. The condition on the row
    itself is checked again when it is locked; that an earlier job of the key is over does not
    change any more. Each handler is read by itself, from the front of the index ``job_due``."""
    return CompiledSQL(
        "WITH picked AS MATERIALIZED (SELECT p.seq FROM unnest(%s::text[]) AS h (handler), "
        f"LATERAL (SELECT j.seq, j.due_at FROM ({_front('j.seq', 'h.handler', '%s')}) AS f "
        f"JOIN {_JOB} AS j ON j.seq = f.seq "
        f"WHERE {_still_due('j')} AND (j.key IS NULL OR j.seq = ({_first('j')})) "
        f"{_ORDER} LIMIT %s FOR UPDATE OF j SKIP LOCKED) AS p ORDER BY p.due_at, p.seq LIMIT %s) "
        f"UPDATE {_JOB} AS t SET due_at = now() + %s::interval, attempts = t.attempts + 1, "
        "error = NULL FROM picked "
        "WHERE t.seq = picked.seq "
        "RETURNING t.seq, t.id::text, t.handler, t.type, t.payload::text, t.attempts, "
        "t.failures, coalesce(extract(epoch FROM now() - t.failed_at), 0)::float8, "
        f"EXISTS (SELECT 1 FROM {INTERNAL}.run_claim WHERE id = 'job:' || t.id)",
        (list(handlers), max(_FRONT, limit), limit, limit, lease),
    )


def rest_jobs(handler: str, /) -> CompiledSQL:
    """Put aside the jobs at the front that wait for an earlier one of their key, when they are many:
    a take looks at the front only. :data:`WAKE_NEXT` brings each back when its turn comes.

    The share lock is on the job they wait for. Who ends that one waits for this transaction, and
    wakes with a later statement, which sees them put aside; if it was faster, the job is locked or
    not open any more, and nothing is put aside behind it."""
    return CompiledSQL(
        f"WITH front AS MATERIALIZED ({_front('j.seq, j.handler, j.key', '%s', str(_FRONT))}), "
        f"behind AS MATERIALIZED (SELECT * FROM (SELECT f.seq, ({_first('f')}) AS first "
        "FROM front AS f WHERE f.key IS NOT NULL) AS b WHERE b.first < b.seq), "
        f"held AS MATERIALIZED (SELECT o.seq FROM {_JOB} AS o "
        f"WHERE o.seq = ANY(ARRAY(SELECT first FROM behind)) AND num_nonnulls(o.done_at) = 0 "
        f"AND (SELECT count(*) FROM behind) >= {_CROWD} FOR SHARE SKIP LOCKED), "
        "resting AS MATERIALIZED (SELECT j.seq FROM behind AS b JOIN held ON held.seq = b.first "
        f"JOIN {_JOB} AS j ON j.seq = b.seq WHERE {_still_due('j')} FOR UPDATE OF j SKIP LOCKED) "
        f"UPDATE {_JOB} AS t SET due_at = now() + {_ASIDE} FROM resting WHERE t.seq = resting.seq "
        "RETURNING t.seq",
        (handler,),
    )


WAKE_NEXT: Final = (
    f"UPDATE {_JOB} AS t SET due_at = t.stored_at FROM {_JOB} AS d WHERE d.seq = %s "
    f"AND t.seq = ({_first('d')}) AND t.handler = d.handler AND t.key = d.key "
    "AND t.attempts = 0 AND t.due_at > now()"
)
"""The job after the one that is over now, if it was put aside: it was never taken. It goes back to
the place it had. This has to be a statement of its own, after the one that ends the first job: its
snapshot is then newer than the lock that one waited for."""


def taken_job(row: tuple[object, ...], /) -> Job:
    return Job(*cast("tuple[int, str, str, str | None, str, int, int, float, bool]", row))


def end_job(job: Job, /) -> tuple[CompiledSQL, ...]:
    done = CompiledSQL(
        f"UPDATE {_JOB} SET done_at = now(), dead_at = NULL, error = NULL "
        f"WHERE seq = %s AND {_OPEN}",
        (job.seq,),
    )
    return (done,) if job.event is None else (done, CompiledSQL(WAKE_NEXT, (job.seq,)))


def postpone_job(job: Job, wait: timedelta, error: str, /, *, counts: bool) -> CompiledSQL:
    change = "due_at = now() + %s::interval, error = %s"
    if not counts:
        return _held(job, change, wait, error)
    return _held(job, change + _FAILED, wait, error, job.failures + 1)


_FAILED: Final = ", failures = %s, failed_at = coalesce(failed_at, now())"
"""The number and not one more: an ending whose answer was lost is written again."""


def bury_job(job: Job, error: str, /) -> CompiledSQL:
    return _held(job, f"dead_at = now(), error = %s{_FAILED}", error, job.failures + 1)


def release_job(job: Job, /) -> CompiledSQL:
    return _held(job, "due_at = now()")


def _held(job: Job, change: str, *values: object) -> CompiledSQL:
    """A change by the worker that has the job: each time it is taken, ``attempts`` goes up, and
    nothing takes it down."""
    return CompiledSQL(
        f"UPDATE {_JOB} SET {change} WHERE seq = %s AND attempts = %s AND {_OPEN} "
        "AND dead_at IS NULL",
        (*values, job.seq, job.attempt),
    )


# --------------------------------------------------------------------------- for an operator

COUNT_JOBS: Final = (
    "SELECT handler, count(*) FILTER (WHERE dead_at IS NULL), "
    "count(*) FILTER (WHERE dead_at IS NOT NULL), "
    "count(DISTINCT key) FILTER (WHERE dead_at IS NOT NULL), "
    "count(*) FILTER (WHERE dead_at IS NULL AND (handler, key) IN "
    f"(SELECT handler, key FROM {_JOB} WHERE {_OPEN} AND dead_at IS NOT NULL AND key IS NOT NULL)), "
    "extract(epoch FROM now() - min(stored_at) FILTER (WHERE dead_at IS NULL))::float8 "
    f"FROM {_JOB} WHERE {_OPEN} GROUP BY handler ORDER BY handler"
)

LIST_DEAD: Final = (
    "SELECT seq, handler, key, error, failures, "
    f"extract(epoch FROM now() - dead_at)::float8 FROM {_JOB} "
    f"WHERE {_OPEN} AND dead_at IS NOT NULL ORDER BY seq"
)

_NOTE: Final = (
    "history = history || jsonb_build_array(jsonb_build_object('at', now(), 'by', session_user, "
    "'did', %s::text, 'why', %s::text, 'error', error, 'attempts', attempts))"
)

RETRY_JOB: Final = (
    f"WITH decided AS (UPDATE {_JOB} SET {_NOTE}, dead_at = NULL, due_at = now(), failures = 0, "
    f"failed_at = NULL, error = NULL WHERE seq = %s AND {_OPEN} AND dead_at IS NOT NULL "
    "RETURNING seq) SELECT seq FROM decided"
)

SKIP_JOB: Final = (
    f"WITH decided AS (UPDATE {_JOB} SET {_NOTE}, done_at = now(), dead_at = NULL "
    f"WHERE seq = %s AND {_OPEN} AND dead_at IS NOT NULL RETURNING seq, id), "
    f"claimed AS (INSERT INTO {INTERNAL}.run_claim (id) SELECT 'job:' || id FROM decided "
    "ON CONFLICT DO NOTHING) SELECT seq FROM decided"
)
"""With its run ID, so that a worker that still holds the job cannot finish it afterwards."""
