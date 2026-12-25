"""Does a database have the tables the entities declare (design sections 8.5 and 10.9, stage ⑥)?

The declared tables are created in a schema of their own, inside a transaction that is rolled
back, and PostgreSQL describes both sides: two descriptions differ only when the tables do.
Alembic's comparison misses some of it (spike 0004), such as the predicate of a ``CHECK`` that
somebody changed by hand under the same name.
"""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

import sqlalchemy as sa

from platina.core.errors import DatabaseError
from platina.core.schema.entities import EntityMap
from platina.migrate.catalog import (
    FoundColumn,
    FoundTable,
    internal_version,
    read_tables,
    refuse_internal_default,
    version_triggers,
)
from platina.migrate.connecting import connected
from platina.migrate.metadata import TRIGGERS, metadata
from platina.sql.dialects.postgresql.ddl import VersionTrigger
from platina.sql.dialects.postgresql.internal import VERSION

_HINTS: Final = {
    "42501": "the comparison creates a schema and rolls it back: `GRANT CREATE ON DATABASE` to the "
    "role and run `platina internal-schema apply --grant-to` with it, or connect as the owner",
    "25006": "the comparison creates a schema and rolls it back, which a replica or a read-only "
    "session cannot do: connect to the primary",
}
_KINDS: Final = {"p": "primary key", "u": "unique constraint", "f": "foreign key", "c": "check"}


@dataclass(frozen=True, slots=True)
class Drift:
    """What :func:`compare_schema` found."""

    differences: tuple[str, ...]
    """One sentence each, starting with the table; none when the database is as declared."""
    undeclared: tuple[str, ...]
    """Tables that no entity declares. Not a difference: another program's, or an entity whose
    module the app does not list."""


def compare_schema(dsn: str, entities: EntityMap, /, *, migrated: bool = True) -> Drift:
    """Compare the declared tables with those of the database, which stays as it is; the role
    needs the right to create a schema there.

    ``migrated=False`` is for a database that another tool migrates (Django, SQLAlchemy). It has
    to have what the declarations say, and may have more: columns that are optional, constraints,
    indexes, other actions of a foreign key. Only ``RESTRICT`` between rows that one statement may
    delete is refused - those of an aggregate, and those that can point at each other: ``NO
    ACTION`` allows it by the SQL standard and ``RESTRICT`` only by what PostgreSQL does today
    (ADR-0010).
    """
    try:
        with connected(dsn) as connection:
            refuse_internal_default(connection)
            found = read_tables(connection)
            triggers = {one.trigger.table: one for one in version_triggers(connection)}
            version = internal_version(connection)
            wanted_triggers, wanted = _as_declared(connection, entities)
    except DatabaseError as error:
        hint = _HINTS.get(error.sqlstate or "")
        if hint is None:
            raise
        raise DatabaseError(str(error.args[0]), sqlstate=error.sqlstate, hint=hint) from error
    differences = [*_internal(version)]
    for name, table in wanted.items():
        if name not in found:
            differences.append(f"{name}: the table does not exist")
            continue
        differences += _columns(name, table, found[name], migrated)
        compare = _same if migrated else _included
        differences += compare(name, table, found[name])
        trigger = wanted_triggers.get(name)
        present = triggers.get(name)
        if trigger is not None and (present is None or not present.is_exactly(trigger)):
            state = "is missing" if present is None else "is not the declared one"
            drop = () if present is None else present.trigger.drop()
            fix = "" if migrated else ": " + "; ".join((*drop, *trigger.create()))
            differences.append(f"{name}: the version trigger {state}{fix}")
        elif trigger is None and present is not None and migrated:
            differences.append(f"{name}: has a version trigger that is not declared")
    if not migrated:
        differences += _restricted(entities, found)
    undeclared = sorted(found.keys() - wanted.keys() - {"alembic_version"})
    return Drift(tuple(differences), tuple(undeclared))


def _as_declared(
    connection: sa.Connection, entities: EntityMap
) -> tuple[dict[str, VersionTrigger], dict[str, FoundTable]]:
    declared = metadata(entities)
    scratch = f"platina_scratch_{uuid.uuid4().hex[:12]}"  # two checks at once do not wait
    connection.execute(sa.text(f"CREATE SCHEMA {scratch}"))
    connection.execute(sa.text(f"SET LOCAL search_path = {scratch}"))
    declared.create_all(connection, checkfirst=False)
    tables = read_tables(connection)
    connection.rollback()
    return declared.info[TRIGGERS], tables


def _internal(version: int | None) -> Iterator[str]:
    if version is None:
        yield "Platina's own tables do not exist: run `platina internal-schema apply`"
    elif version < VERSION:
        yield (
            f"Platina's own tables are at version {version} and this release needs {VERSION}: "
            "run `platina internal-schema apply`"
        )


def _columns(name: str, wanted: FoundTable, found: FoundTable, migrated: bool) -> Iterator[str]:
    for column, declared in wanted.columns.items():
        present = found.columns.get(column)
        if present is None:
            yield f"{name}.{column}: the column does not exist"
        elif _shape(declared) != _shape(present):
            yield f"{name}.{column}: declared {_shape(declared)}, is {_shape(present)}"
        elif declared.default != present.default and (migrated or present.default is None):
            yield (f"{name}.{column}: declared {_default(declared)}, has {_default(present)}")
    for column, present in found.columns.items():
        if column in wanted.columns:
            continue
        required = not (present.nullable or present.identity or present.default)
        if migrated:
            yield f"{name}.{column}: the column is not declared"
        elif required:
            yield (
                f"{name}.{column}: the column is not declared and has to have a value, so no new "
                "row can be written"
            )


def _restricted(entities: EntityMap, found: dict[str, FoundTable]) -> Iterator[str]:
    aggregates = {info.table: info.root or info.cls for info in entities.entities}
    points: dict[type[object], set[type[object]]] = {root: set() for root in aggregates.values()}
    keys = [
        (name, aggregates[name], aggregates[one.target], one.definition)
        for name in sorted(aggregates.keys() & found.keys())
        for one in found[name].constraints
        if one.kind == "f" and one.target in aggregates
    ]
    for _, holder, target, _ in keys:
        points[holder].add(target)
    for name, holder, target, definition in keys:
        if "ON DELETE RESTRICT" in definition and holder in _reached(target, points):
            yield (
                f"{name}: {definition}: one statement may delete both rows, and PostgreSQL does "
                "not promise that RESTRICT allows it; use NO ACTION, the default"
            )


def _reached(
    start: type[object], points: dict[type[object], set[type[object]]]
) -> set[type[object]]:
    """``start`` and every aggregate that its foreign keys lead to."""
    reached, left = {start}, [start]
    while left:
        new = points[left.pop()] - reached
        reached |= new
        left += new
    return reached


def _shape(column: FoundColumn) -> str:
    identity = {
        "": "",
        "a": " GENERATED ALWAYS AS IDENTITY",
        "d": " GENERATED BY DEFAULT AS IDENTITY",
    }
    generated = f" GENERATED ALWAYS AS ({column.default})" if column.generated else ""
    return (
        column.type
        + ("" if column.nullable else " NOT NULL")
        + identity[column.identity]
        + generated
    )


def _default(column: FoundColumn) -> str:
    return "no default" if column.default is None else f"DEFAULT {column.default}"


def _same(name: str, wanted: FoundTable, found: FoundTable) -> Iterator[str]:
    """Constraints and indexes are the declared ones, whatever their names are."""
    ours, theirs = _described(wanted), _described(found)
    yield from (f"{name}: has no {one}" for one in sorted(ours - theirs))
    yield from (f"{name}: has an undeclared {one}" for one in sorted(theirs - ours))


def _described(table: FoundTable) -> set[str]:
    constraints = {f"{_KINDS[one.kind]} {one.definition}" for one in table.constraints}
    return constraints | {
        f"{'unique ' if one.unique else ''}index {one.definition}"
        for one in table.indexes
        if not one.constraint
    }


def _included(name: str, wanted: FoundTable, found: FoundTable) -> Iterator[str]:
    """The declared constraints and indexes hold, in one form or another."""
    keys = {(one.kind, one.columns) for one in found.constraints if one.kind == "p"}
    references = {(one.columns, one.target) for one in found.constraints if one.kind == "f"}
    checks = {one.definition for one in found.constraints if one.kind == "c"}
    for one in wanted.constraints:
        match one.kind:
            case "p":
                held = (one.kind, one.columns) in keys
            case "u":
                continue  # its index says it: another tool may have made only that
            case "f":
                held = (one.columns, one.target) in references
            case "c":
                held = one.definition in checks
        if not held:
            yield f"{name}: has no {_KINDS[one.kind]} {one.definition}"
    for index in wanted.indexes:
        if not any(
            one.definition == index.definition and one.unique >= index.unique
            for one in found.indexes
        ):
            yield f"{name}: has no {'unique ' if index.unique else ''}index {index.definition}"
