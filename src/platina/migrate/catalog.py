"""What a database has, read from PostgreSQL's catalog: only the connection's default schema,
where Platina creates tables. A run also finds a table in a later schema of the `search_path`."""

from dataclasses import dataclass
from typing import Final, Literal

import sqlalchemy as sa

from platina.core.errors import UsageError
from platina.sql.dialects.postgresql.ddl import VERSION_TRIGGER, VersionTrigger
from platina.sql.dialects.postgresql.internal import INTERNAL, READ_VERSION

_BEFORE_UPDATE_EACH_ROW: Final = 1 + 2 + 16
"""``pg_trigger.tgtype``: the bits ROW, BEFORE and UPDATE."""


def verbatim(sql: str, /) -> sa.TextClause:
    """``sql`` with nothing in it taken for a parameter."""
    return sa.text(sql.replace(":", r"\:"))


def refuse_internal_default(connection: sa.Connection, /) -> None:
    """With the internal schema as the default one, Alembic would compare Platina's own tables
    with the entities and propose to drop them (ADR-0009)."""
    if connection.scalar(sa.text("SELECT current_schema()")) == INTERNAL:
        raise UsageError(
            f"the default schema of the connection is {INTERNAL}, where Platina keeps its own "
            "tables",
            hint=f"connect with a `search_path` that does not start with {INTERNAL}, as a role "
            "with another name",
        )


def internal_version(connection: sa.Connection, /) -> int | None:
    """The version of the internal schema; ``None`` without one."""
    if connection.scalar(verbatim(f"SELECT to_regclass('{INTERNAL}.schema_version')")) is None:
        return None
    version: int = connection.scalar(verbatim(READ_VERSION))
    return version


# --------------------------------------------------------------------------- version triggers


@dataclass(frozen=True, slots=True)
class FoundTrigger:
    trigger: VersionTrigger
    fires: bool
    """Before each ``UPDATE`` without a condition, as Platina creates it, and not disabled."""

    def is_exactly(self, wanted: VersionTrigger | None, /) -> bool:
        return self.fires and self.trigger == wanted


_TRIGGERS: Final = """
SELECT c.relname, p.proname, p.prosrc,
       t.tgtype = :kind AND t.tgenabled IN ('O', 'A') AND t.tgqual IS NULL AND t.tgattr = ''
FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid
JOIN pg_proc p ON p.oid = t.tgfoid
WHERE c.relnamespace = current_schema()::regnamespace AND t.tgname = :name
ORDER BY c.relname
"""


def version_triggers(connection: sa.Connection, /) -> list[FoundTrigger]:
    rows = connection.execute(
        sa.text(_TRIGGERS), {"kind": _BEFORE_UPDATE_EACH_ROW, "name": VERSION_TRIGGER}
    )
    return [
        FoundTrigger(VersionTrigger(table, function, body), fires)
        for table, function, body, fires in rows
    ]


# --------------------------------------------------------------------------- tables


@dataclass(frozen=True, slots=True)
class FoundColumn:
    type: str
    nullable: bool
    identity: Literal["", "a", "d"]
    """Never, ``ALWAYS`` or ``BY DEFAULT``."""
    default: str | None
    """The expression, also of a generated column."""
    generated: bool = False
    """``GENERATED ALWAYS AS (expression)``: no program can write it."""


@dataclass(frozen=True, slots=True)
class FoundConstraint:
    kind: Literal["p", "u", "f", "c"]
    columns: tuple[str, ...]
    target: str | None
    """The table a foreign key refers to."""
    definition: str


@dataclass(frozen=True, slots=True)
class FoundIndex:
    """An index, also one that belongs to a constraint."""

    unique: bool
    definition: str
    """From ``USING`` on: without the names of the index and the table."""
    constraint: bool


@dataclass(slots=True)
class FoundTable:
    columns: dict[str, FoundColumn]
    constraints: set[FoundConstraint]
    indexes: set[FoundIndex]


_COLUMNS: Final = """
SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
       a.attidentity, pg_get_expr(d.adbin, d.adrelid), a.attgenerated <> ''
FROM pg_class c
LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
WHERE c.relnamespace = current_schema()::regnamespace AND c.relkind IN ('r', 'p')
  AND NOT c.relispartition
ORDER BY c.relname, a.attnum
"""

_CONSTRAINTS: Final = """
SELECT c.relname, k.contype::text, r.relname, pg_get_constraintdef(k.oid),
       ARRAY(SELECT a.attname::text FROM unnest(k.conkey) WITH ORDINALITY AS u (num, at)
             JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.num ORDER BY u.at)
FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid
LEFT JOIN pg_class r ON r.oid = k.confrelid
WHERE c.relnamespace = current_schema()::regnamespace AND k.contype IN ('p', 'u', 'f', 'c')
"""

_INDEXES: Final = """
SELECT c.relname, i.indisunique, pg_get_indexdef(i.indexrelid),
       EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = i.indexrelid
               AND k.contype IN ('p', 'u', 'x'))
FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid
WHERE c.relnamespace = current_schema()::regnamespace AND i.indisvalid
"""


def read_tables(connection: sa.Connection, /) -> dict[str, FoundTable]:
    """The tables of the default schema, partitions left out."""
    tables: dict[str, FoundTable] = {}
    for table, name, *column in connection.execute(sa.text(_COLUMNS)):
        found = tables.setdefault(table, FoundTable({}, set(), set()))
        if name is not None:
            found.columns[name] = FoundColumn(*column)
    for table, kind, target, definition, columns in connection.execute(verbatim(_CONSTRAINTS)):
        if table in tables:
            constraint = FoundConstraint(kind, tuple(columns), target, definition)
            tables[table].constraints.add(constraint)
    for table, unique, definition, constraint in connection.execute(verbatim(_INDEXES)):
        if table in tables:
            after_names = definition[definition.index(" USING ") + 1 :]
            tables[table].indexes.add(FoundIndex(unique, after_names, constraint))
    return tables
