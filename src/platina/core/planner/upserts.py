"""The rows that inline projections write in a commit (design 4.10, 10.7; ADR-0018)."""

from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any

from platina.core.changes.types import Op, OpKind
from platina.core.planner.rows import ColumnWrite, check_values, column_writes
from platina.core.schema.entities import ColumnInfo, EntityInfo


@dataclass(frozen=True, slots=True, eq=False)
class ReadModelRow:
    """What a commit does to one row of a read model. ``ops`` holds each column once;
    ``projections`` are the names of those that wrote it."""

    entity: EntityInfo
    starts: tuple[tuple[ColumnInfo, object], ...]
    key: object
    ops: tuple[Op[Any], ...]
    projections: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UpsertRows:
    """Rows of one table that are inserted, or written in the same way when they exist. Each of
    ``rows`` is the key, a value per ``columns`` and one per ``starts``, which only a new row
    takes. An increment of a new row starts at 0. No key is there twice."""

    entity: EntityInfo
    columns: tuple[tuple[ColumnInfo, OpKind], ...]
    starts: tuple[ColumnInfo, ...]
    version: str | None
    rows: tuple[tuple[object, ...], ...]
    projections: tuple[str, ...]


def plan_upserts(rows: Sequence[ReadModelRow], /) -> tuple[UpsertRows, ...]:
    """One statement per table and set of columns, by the name of the table, and the rows of a
    statement by their key: two commits that write the same columns of the same rows take their
    locks in one order. With other columns they may not, and a deadlock is retried."""
    groups: dict[Hashable, list[tuple[ReadModelRow, tuple[ColumnWrite, ...]]]] = {}
    for row in sorted(rows, key=lambda one: one.entity.table):
        writes = column_writes(row.entity, row.ops)
        columns = tuple((write.column.name, write.kind) for write in writes)
        groups.setdefault((row.entity.table, columns), []).append((row, writes))
    return tuple(_statement(group) for group in groups.values())


def _statement(group: Sequence[tuple[ReadModelRow, tuple[ColumnWrite, ...]]]) -> UpsertRows:
    first, writes = group[0]
    info = first.entity
    written = {write.column.name for write in writes}
    starts = [(column, value) for column, value in first.starts if column.name not in written]
    ordered = sorted(group, key=lambda one: _sortable(one[0].key))
    return UpsertRows(
        entity=info,
        columns=tuple((write.column, write.kind) for write in writes),
        starts=tuple(column for column, _ in starts),
        version=info.version,
        rows=tuple(_values(row, found, [value for _, value in starts]) for row, found in ordered),
        projections=tuple(dict.fromkeys(name for row, _ in group for name in row.projections)),
    )


def _values(
    row: ReadModelRow, writes: Sequence[ColumnWrite], starts: Sequence[object]
) -> tuple[object, ...]:
    values = {write.column.name: write.value for write in writes}
    check_values(row.entity, {row.entity.key: row.key, **values})
    return (row.key, *values.values(), *starts)


def _sortable(key: Any) -> Any:
    """The keys of one table have one type. All the types a key may have are ordered but an enum,
    whose members are stored as their values."""
    return key.value if isinstance(key, Enum) else key
