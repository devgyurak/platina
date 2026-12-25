"""PostgreSQL 14+ (design 8.6, 10.6)."""

from collections.abc import Mapping, Sequence
from datetime import timedelta
from functools import partial
from types import MappingProxyType
from typing import Final, cast

from platina.core.engine.dialect import (
    START,
    CompiledSQL,
    DialectCapabilities,
    HandedOut,
    Job,
    LogRow,
    NewJob,
    Place,
    RemainingMs,
)
from platina.core.plan.options import Isolation, ReadLevel
from platina.core.planner.commit import DeleteFrom, DeleteRows, InsertRows, UpdateRows
from platina.core.planner.events import AppendEvents, Bump
from platina.core.planner.rows import FIRST_VERSION
from platina.core.planner.upserts import UpsertRows
from platina.core.schema.entities import ColumnInfo
from platina.core.schema.mapping import ColumnKind, ColumnType
from platina.sql.compiler.compiler import Compiler
from platina.sql.compiler.text import Slots, quoted
from platina.sql.compiler.values import bound_all
from platina.sql.dialects.postgresql import jobs
from platina.sql.dialects.postgresql.internal import INTERNAL

_CREATED: Final = "platina.created_"
"""Settings that end with the transaction and hold created keys, as JSON."""

CAPABILITIES: Final = DialectCapabilities(
    update_returning=True,
    data_modifying_cte=True,
    pipeline=True,
    copy=True,
    ssi=True,
)

_TYPES: Final[Mapping[ColumnKind, str]] = MappingProxyType(
    {
        "bigint": "bigint",
        "double": "double precision",
        "numeric": "numeric",
        "text": "text",
        # Not ``varchar(n)``: a cast to it cuts a longer value without an error, while storing the
        # text in the column refuses it.
        "varchar": "text",
        "boolean": "boolean",
        "date": "date",
        "timestamptz": "timestamptz",
        "uuid": "uuid",
        "enum_text": "text",
    }
)


RESULT_KINDS: Final[Mapping[int, ColumnKind]] = MappingProxyType(
    {
        **dict.fromkeys((20, 21, 23), "bigint"),  # int8, int2, int4
        **dict.fromkeys((700, 701), "double"),
        1700: "numeric",
        **dict.fromkeys((25, 1042, 1043, 19), "text"),  # text, bpchar, varchar, name
        16: "boolean",
        1082: "date",
        1184: "timestamptz",
        2950: "uuid",
    }
)
"""The kind of each built-in type, by its OID, which PostgreSQL never changes."""

_READS: Final[Mapping[ReadLevel, str]] = MappingProxyType(
    {
        "statement": "READ COMMITTED READ ONLY",
        "snapshot": "REPEATABLE READ READ ONLY",
        "serializable": "SERIALIZABLE READ ONLY DEFERRABLE",
    }
)


type _Described = tuple[str, int, str | None, str, int, float | None, float | None]
type _Event = tuple[str | None, int | None, str | None, float | None]


class PostgresCompiler(Compiler):
    @property
    def capabilities(self) -> DialectCapabilities:
        return CAPABILITIES

    def type_name(self, column: ColumnType, /) -> str:
        found = _TYPES.get(column.kind)
        if found is None:
            raise NotImplementedError(f"a parameter of a {column.kind} column (#70)")
        return found

    def is_one_of(self, column: str, slot: str, of: ColumnType, /) -> str:
        return f"{column} = ANY({slot}::{self.type_name(of)}[])"

    def insert(self, statement: InsertRows, slots: Slots, /) -> str:
        made = statement.entity.identity
        return self._insert(statement, slots) + (
            "" if made is None else f" RETURNING {quoted(made)}"
        )

    def keeping_keys(self, insert: CompiledSQL, number: int, /) -> CompiledSQL:
        return CompiledSQL(
            # A trigger can skip every row; there is no key then.
            f"WITH made (id) AS ({insert.sql}), kept AS MATERIALIZED (SELECT set_config("
            f"'{_CREATED}{number}', coalesce((SELECT jsonb_agg(id) FROM made), '[]')::text, true) "
            "AS keys) "
            "SELECT made.id FROM made, kept WHERE kept.keys IS NOT NULL",
            insert.params,
        )

    def _insert(self, statement: InsertRows, slots: Slots) -> str:
        table = quoted(statement.entity.table)
        if not statement.columns:
            # Every column is the database's to fill.
            return (
                f"INSERT INTO {table} SELECT FROM generate_series(1, {slots.take(_same)}::bigint)"
            )
        names = ", ".join(quoted(column.name) for column in statement.columns)
        arrays = ", ".join(self._array(column, slots) for column in statement.columns)
        return f"INSERT INTO {table} ({names}) SELECT * FROM unnest({arrays})"

    def update(self, statement: UpdateRows, slots: Slots, /) -> str:
        info = statement.entity
        key = next(column for column in info.columns if column.name == info.key)
        written = [(column, kind, f"c{at}") for at, (column, kind) in enumerate(statement.columns)]
        arrays = [self._array(key, slots), *(self._array(one, slots) for one, _, _ in written)]
        sets = [
            f"{quoted(column.name)} = "
            + (f"t.{quoted(column.name)} + v.{name}" if kind == "add" else f"v.{name}")
            for column, kind, name in written
        ]
        if statement.version is not None:
            version = quoted(statement.version)
            sets.append(f"{version} = t.{version} + 1")
        names = ", ".join(["k", *(name for _, _, name in written)])
        return (
            f"UPDATE {quoted(info.table)} AS t SET {', '.join(sets)} "
            f"FROM unnest({', '.join(arrays)}) AS v ({names}) WHERE t.{quoted(info.key)} = v.k"
        )

    def upsert(self, statement: UpsertRows, slots: Slots, /) -> str:
        """A new row takes the values as they are: an increment starts at 0."""
        info = statement.entity
        key = info.column(info.key)
        given = [key, *(column for column, _ in statement.columns), *statement.starts]
        arrays = ", ".join(self._array(column, slots) for column in given)
        names = [quoted(column.name) for column in given]
        sets = [
            f"{name} = " + (f"t.{name} + EXCLUDED.{name}" if kind == "add" else f"EXCLUDED.{name}")
            for name, (_, kind) in zip(names[1:], statement.columns, strict=False)
        ]
        values = "*"
        if statement.version is not None:
            version = quoted(statement.version)
            names.append(version)
            values = f"*, {FIRST_VERSION}"
            sets.append(f"{version} = t.{version} + 1")
        return (
            f"INSERT INTO {quoted(info.table)} AS t ({', '.join(names)}) "
            f"SELECT {values} FROM unnest({arrays}) "
            f"ON CONFLICT ({quoted(key.name)}) DO UPDATE SET {', '.join(sets)}"
        )

    def delete(self, statement: DeleteRows, slots: Slots, /) -> str:
        *others, last = [self._delete_from(target, slots) for target in statement.targets]
        if not others:
            return last
        parts = ", ".join(f"d{at} AS ({one})" for at, one in enumerate(others))
        return f"WITH {parts} {last}"

    def append_events(self, statement: AppendEvents, /) -> CompiledSQL:
        """The rows get their ``seq`` in this order: the ``ORDER BY`` runs before the identity
        column is filled."""
        rows = statement.rows
        bumps = [self._bump(at, bump) for at, bump in enumerate(statement.bumps)]
        bumped = " UNION ALL ".join(
            f"SELECT {at} AS root, id, version FROM b{at}" for at in range(len(bumps))
        )
        roots = {bump.entity.cls: at for at, bump in enumerate(statement.bumps)}
        waiting = [roots.get(one.info.aggregate) if one.version is None else None for one in rows]
        columns: list[list[object]] = [
            [one.info.name for one in rows],
            [_class_name(one.info.aggregate) for one in rows],
            [str(one.key) for one in rows],
            [one.version for one in rows],
            [one.payload for one in rows],
        ]
        version, joined, head = "e.version", "", ""
        if bumps:
            columns.append(list(waiting))
            version = "coalesce(e.version, b.version)"
            joined = " LEFT JOIN bumped AS b ON b.root = e.root AND b.id = e.aggregate_id"
            head = f"WITH {', '.join(sql for sql, _ in bumps)}, bumped AS ({bumped}) "
        names = [
            "type",
            "aggregate",
            "aggregate_id",
            "version",
            "payload",
            *(["root"] * bool(bumps)),
        ]
        kinds = ["text", "text", "text", "bigint", "text", "integer"]
        arrays = ", ".join(f"%s::{kind}[]" for kind, _ in zip(kinds, columns, strict=False))
        return CompiledSQL(
            f"{head}INSERT INTO {INTERNAL}.event_log "
            "(type, aggregate, aggregate_id, aggregate_version, position, payload) "
            f"SELECT e.type, e.aggregate, e.aggregate_id, {version}, e.n - 1, e.payload::jsonb "
            f"FROM unnest({arrays}) WITH ORDINALITY AS e ({', '.join(names)}, n){joined} "
            "ORDER BY e.n",
            (*(keys for _, keys in bumps), *columns),
        )

    def _bump(self, at: int, bump: Bump) -> tuple[str, list[object]]:
        info = bump.entity
        key = info.column(info.key)
        if info.version is None:
            raise TypeError(f"{info.cls.__qualname__} has no version to write")
        version = quoted(info.version)
        return (
            f"b{at} AS (UPDATE {quoted(info.table)} SET {version} = {version} + 1 "
            f"WHERE {quoted(key.name)} = ANY(%s::{self.type_name(key.type)}[]) "
            f"RETURNING {quoted(key.name)}::text AS id, {version} AS version)",
            bound_all(key.type.kind, bump.keys),
        )

    def result_kind(self, type_id: int, /) -> ColumnKind | None:
        return RESULT_KINDS.get(type_id)

    # ------------------------------------------------------------------- the transaction

    def begin(self, isolation: Isolation, /) -> CompiledSQL:
        return CompiledSQL(f"BEGIN ISOLATION LEVEL {isolation.value}")

    def begin_read(self, level: ReadLevel, /) -> CompiledSQL:
        """``DEFERRABLE`` waits for a moment from which nothing can fail, so a serializable read
        is never aborted."""
        return CompiledSQL(f"BEGIN ISOLATION LEVEL {_READS[level]}")

    def budget(self) -> CompiledSQL:
        return CompiledSQL(
            "SELECT set_config('statement_timeout', %s, true)", (RemainingMs.REMAINING_MS,)
        )

    def budget_of_a_wait(self) -> CompiledSQL:
        """``SELECT set_config(...)`` would itself wait for the snapshot, without a limit yet."""
        return CompiledSQL(
            f"SET LOCAL statement_timeout = {RemainingMs.IN_TEXT.value}", (RemainingMs.IN_TEXT,)
        )

    def claim(self, run_id: str, /) -> CompiledSQL:
        return CompiledSQL(f"INSERT INTO {INTERNAL}.run_claim (id) VALUES (%s)", (run_id,))

    def store_result(
        self, run_id: str, fingerprint: bytes, result: str, /, created: Sequence[str] = ()
    ) -> CompiledSQL:
        kept = ", ".join(
            f"jsonb_build_array(%s::text, current_setting('{_CREATED}{number}')::jsonb)"
            for number, _ in enumerate(created)
        )
        return CompiledSQL(
            f"INSERT INTO {INTERNAL}.run_result (id, fingerprint, result) "
            "VALUES (%s, %s, jsonb_set(%s::text::jsonb, '{created}', "
            f"jsonb_build_array({kept})))",
            (run_id, fingerprint, result, *created),
        )

    def stored_result(self, run_id: str, /) -> tuple[CompiledSQL, CompiledSQL, CompiledSQL]:
        return (
            CompiledSQL("BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY"),
            CompiledSQL(
                f"SELECT fingerprint, xid::text, result::text FROM {INTERNAL}.run_result "
                "WHERE id = %s",
                (run_id,),
            ),
            self.commit(),
        )

    def read_log(self, consumer: str, event: str, limit: int, /) -> tuple[CompiledSQL, ...]:
        """One statement, so that the place, the events and the oldest open transaction are of
        one snapshot. The comparisons take scalar subqueries, which the index can use."""
        place = "((SELECT xid FROM at), (SELECT seq FROM at))"
        upto = "((SELECT xid FROM upto), (SELECT seq FROM upto))"
        oldest = "pg_snapshot_xmin(pg_current_snapshot())"
        age = "extract(epoch FROM clock_timestamp() - stored_at)::float8"
        log = f"{INTERNAL}.event_log"
        text = (
            "WITH found AS (SELECT xid, seq FROM "
            f"{INTERNAL}.consumer WHERE name = %s), "
            "at AS (SELECT coalesce((SELECT xid FROM found), '0'::xid8) AS xid, "
            "coalesce((SELECT seq FROM found), 0) AS seq), "
            "batch AS MATERIALIZED (SELECT xid, seq, type, payload, stored_at "
            f"FROM {log} WHERE (xid, seq) > {place} AND xid < {oldest} "
            "ORDER BY xid, seq LIMIT %s), "
            "upto AS (SELECT xid, seq FROM (SELECT xid, seq FROM batch UNION ALL "
            "SELECT xid, seq FROM at) AS seen ORDER BY xid DESC, seq DESC LIMIT 1), "
            f"events AS (SELECT xid, seq, payload, {age} AS age FROM batch WHERE type = %s) "
            f"SELECT at.xid::text, at.seq, CASE WHEN at.xid >= {oldest} THEN at.xid ELSE "
            f"(SELECT xid FROM {log} WHERE xid >= pg_snapshot_xmax(pg_current_snapshot()) "
            "ORDER BY xid LIMIT 1) END::text, upto.xid::text, upto.seq, "
            f"(SELECT {age} FROM {log} WHERE (xid, seq) > {upto} AND xid < {oldest} "
            "ORDER BY xid, seq LIMIT 1), "
            f"(SELECT {age} FROM {log} WHERE xid >= {oldest} ORDER BY xid, seq LIMIT 1), "
            "events.xid::text, events.seq, events.payload::text, events.age "
            "FROM at CROSS JOIN upto LEFT JOIN events ON true ORDER BY events.xid, events.seq"
        )
        return (
            CompiledSQL("BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY"),
            CompiledSQL(text, (consumer, limit, event)),
            self.commit(),
        )

    def log_row(self, row: tuple[object, ...], /) -> LogRow:
        described, event = cast("_Described", row[:7]), cast("_Event", row[7:])
        at, at_seq, ahead, upto, upto_seq, more, held = described
        xid, seq, payload, age = event
        return LogRow(
            at=Place(at, at_seq),
            ahead=ahead,
            upto=Place(upto, upto_seq),
            more=more,
            held=held,
            event=None if xid is None or seq is None else Place(xid, seq),
            payload=payload,
            age=age,
        )

    def move_consumer(self, consumer: str, before: Place, after: Place, /) -> CompiledSQL:
        """A consumer without a place is at the start; two workers that add it meet at its key. One
        with a place has to have it still: ``forget`` may have removed it meanwhile."""
        if before != START:
            return CompiledSQL(
                f"WITH moved AS (UPDATE {INTERNAL}.consumer SET xid = %s::text::xid8, "
                "seq = %s::bigint, moved_at = now() WHERE name = %s "
                "AND (xid, seq) = (%s::text::xid8, %s::bigint) RETURNING 1) "
                f"INSERT INTO {INTERNAL}.consumer (name, xid, seq) "
                "SELECT %s, NULL, 0 WHERE NOT EXISTS (SELECT 1 FROM moved)",
                (*after, consumer, *before, consumer),
            )
        return CompiledSQL(
            f"INSERT INTO {INTERNAL}.consumer AS c (name, xid, seq) "
            "VALUES (%s, %s::text::xid8, %s::bigint) ON CONFLICT (name) DO UPDATE SET "
            "xid = NULL",
            (consumer, *after),
        )

    def add_jobs(self, given: Sequence[NewJob], /) -> CompiledSQL:
        return jobs.add_jobs(given)

    def hand_out(
        self, handler: str, events: Sequence[str], limit: int, /
    ) -> tuple[CompiledSQL, ...]:
        return jobs.BEGIN, jobs.hand_out(handler, events, limit), self.commit()

    def handed_out(self, row: tuple[object, ...], /) -> HandedOut:
        return jobs.handed_out(row)

    def take_jobs(
        self, handlers: Sequence[str], limit: int, lease: timedelta, /, *, keyed: bool
    ) -> tuple[CompiledSQL, ...]:
        rest = map(jobs.rest_jobs, handlers if keyed else ())
        return jobs.BEGIN, *rest, jobs.take_jobs(handlers, limit, lease), self.commit()

    def taken_job(self, row: tuple[object, ...], /) -> Job:
        return jobs.taken_job(row)

    def end_job(self, job: Job, /) -> tuple[CompiledSQL, ...]:
        return jobs.end_job(job)

    def postpone_job(
        self, job: Job, wait: timedelta, error: str, /, *, counts: bool
    ) -> CompiledSQL:
        return jobs.postpone_job(job, wait, error, counts=counts)

    def bury_job(self, job: Job, error: str, /) -> CompiledSQL:
        return jobs.bury_job(job, error)

    def release_job(self, job: Job, /) -> CompiledSQL:
        return jobs.release_job(job)

    def begin_internal(self) -> CompiledSQL:
        return jobs.BEGIN

    def transaction_id(self) -> CompiledSQL:
        return CompiledSQL("SELECT pg_current_xact_id()::text")

    def position(self) -> CompiledSQL:
        """The insert position: the write position can be behind a commit that did not wait for
        its flush (design 8.4)."""
        return CompiledSQL("SELECT pg_current_wal_insert_lsn()::text")

    def _delete_from(self, target: DeleteFrom, slots: Slots) -> str:
        return (
            f"DELETE FROM {quoted(target.entity.table)} "
            f"WHERE {quoted(target.column.name)} = ANY({self._array(target.column, slots)})"
        )

    def _array(self, column: ColumnInfo, slots: Slots) -> str:
        slot = slots.take(partial(bound_all, column.type.kind))
        return f"{slot}::{self.type_name(column.type)}[]"


def _class_name(cls: type[object]) -> str:
    return f"{cls.__module__}.{cls.__qualname__}"


def _same(value: object) -> object:
    return value
