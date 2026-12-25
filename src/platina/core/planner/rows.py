"""The row operations of a commit: what each writes, and the column values it leaves and takes.

A ``Record`` says what happened to rows in the terms of the use case: a root and its children, a
value and its parts. The planner works on tables and columns, so each write becomes one operation
per row, with an embedded value split into its columns and the root's ``version`` increment as an
operation of its own (design 10.7).
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from platina.core.changes.fold import applied
from platina.core.changes.record import (
    ChildDelete,
    ChildInsert,
    ChildUpdate,
    Record,
    RowDelete,
    RowInsert,
    RowUpdate,
)
from platina.core.changes.types import Op, OpKind
from platina.core.errors import UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.schema.entities import ColumnInfo, EntityInfo, EntityMap
from platina.core.schema.mapping import accepts, class_of, mismatch_hint, mismatch_message
from platina.core.snapshot.ids import is_fallback_id
from platina.core.snapshot.shape import shape_of
from platina.core.snapshot.storage import UNSET, LoadedRow, NewRow, state_of

_NOT_GIVEN: Final = object()
FIRST_VERSION = 1
"""The ``version`` of a new row; every write of the row adds one."""


@dataclass(frozen=True, slots=True)
class ColumnWrite:
    """``column = value``, or ``column = column + value`` for ``"add"``."""

    column: ColumnInfo
    kind: OpKind
    value: object


@dataclass(frozen=True, slots=True, eq=False)
class InsertRow:
    """``new`` holds the columns that have a value; the database fills the others."""

    info: EntityInfo
    new: Mapping[str, object]

    @property
    def key(self) -> object:
        return self.new.get(self.info.key, UNSET)


@dataclass(frozen=True, slots=True, eq=False)
class UpdateRow:
    """``old`` and ``new`` are the whole row before and after; ``version`` is the column to
    increment."""

    info: EntityInfo
    key: object
    writes: tuple[ColumnWrite, ...]
    version: str | None
    old: Mapping[str, object]
    new: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class OwnedTable:
    """The rows of an owned relation: the child and its ``parent_fk`` column."""

    info: EntityInfo
    column: ColumnInfo


@dataclass(frozen=True, slots=True, eq=False)
class DeleteRow:
    """A row and every row its root owns, which may not be loaded: only the tables are known."""

    info: EntityInfo
    key: object
    old: Mapping[str, object]
    owned: tuple[OwnedTable, ...]


type RowOp = InsertRow | UpdateRow | DeleteRow


def row_ops(record: Record, entities: EntityMap, /) -> tuple[RowOp, ...]:
    """One operation per row, in the order the rows were first written."""
    return tuple(_ops(record, entities))


def _ops(record: Record, entities: EntityMap) -> Iterator[RowOp]:
    for write in record.writes:
        info = entities.entity(type(write.row))
        match write:
            case RowInsert(row, children):
                yield _insert(info, _values(row))
                for added in children:
                    yield _insert(entities.entity(type(added.item)), added.values)
            case RowDelete(row):
                owned = tuple(
                    _owned(entities.entity(relation.target), relation.key)
                    for relation in info.relations
                    if relation.kind == "owns_many"
                )
                yield _delete(info, _values(row), owned)
            case RowUpdate(row, ops, children):
                root = _update(info, _values(row), ops)
                if root.writes or root.version is not None:
                    yield root
                for child in children:
                    item_info = entities.entity(type(child.item))
                    match child:
                        case ChildInsert(_, _, values):
                            yield _insert(item_info, values)
                        case ChildUpdate(_, item, item_ops):
                            yield _update(item_info, _values(item), item_ops)
                        case ChildDelete(_, item):
                            yield _delete(item_info, _values(item), ())


def row_values(info: EntityInfo, entity: object, /) -> dict[str, object]:
    """The columns of the row ``entity`` is a snapshot of, by name."""
    return _columns(info, _values(entity))


def _values(entity: object) -> tuple[object, ...]:
    row = state_of(entity)
    if not isinstance(row, (NewRow, LoadedRow)):
        raise TypeError("a write holds the row it was made from")
    return row.values


def _owned(info: EntityInfo, path: tuple[str, ...]) -> OwnedTable:
    return OwnedTable(info, info.column(*path))


# --------------------------------------------------------------------------- one row


def _insert(info: EntityInfo, values: tuple[object, ...]) -> InsertRow:
    row = _columns(info, values)
    if info.version is not None:
        row[info.version] = FIRST_VERSION
    given = {name: value for name, value in row.items() if value is not UNSET}
    check_values(info, given)
    return InsertRow(info, given)


def _update(info: EntityInfo, values: tuple[object, ...], ops: Sequence[Op[Any]]) -> UpdateRow:
    old = _columns(info, values)
    new = _columns(info, applied(values, shape_of(info.cls), ops))
    writes = column_writes(info, ops)
    check_values(
        info, {info.key: old[info.key], **{write.column.name: write.value for write in writes}}
    )
    return UpdateRow(info, old[info.key], writes, info.version, old, new)


def _delete(
    info: EntityInfo, values: tuple[object, ...], owned: tuple[OwnedTable, ...]
) -> DeleteRow:
    old = _columns(info, values)
    check_values(info, {info.key: old[info.key]})
    return DeleteRow(info, old[info.key], old, owned)


def _columns(info: EntityInfo, values: tuple[object, ...]) -> dict[str, object]:
    """The value of every column, an embedded value split into its parts."""
    fields = dict(zip(shape_of(info.cls).names, values, strict=True))
    for column in info.columns:
        value = fields[column.path[0]]
        if column.embedded is None or value is UNSET or isinstance(value, column.embedded):
            continue
        raise _refused(info, column.path[:1], column.embedded, value)
    return {column.name: _part(fields[column.path[0]], column.path[1:]) for column in info.columns}


def _part(value: object, path: tuple[str, ...]) -> object:
    for name in path:
        if value is UNSET:
            return UNSET
        value = vars(value)[name]
    return value


def column_writes(info: EntityInfo, ops: Sequence[Op[Any]], /) -> tuple[ColumnWrite, ...]:
    """The columns ``ops`` write, in the order of the table, so that two rows written with the
    same columns are one statement."""
    found = [write for op in ops for write in _column_writes(info, op)]
    return tuple(
        write for column in info.columns for write in found if write.column.name == column.name
    )


def _column_writes(info: EntityInfo, op: Op[Any]) -> Iterator[ColumnWrite]:
    """The columns ``op`` writes: one, or each part of an embedded value assigned whole."""
    path = _path(op.ref)
    for column in info.columns:
        if column.path[: len(path)] == path:
            yield ColumnWrite(column, op.kind, _part(op.value, column.path[len(path) :]))


def _path(ref: ColumnRef) -> tuple[str, ...]:
    return (ref.name,) if ref.part is None else (ref.name, *_path(ref.part))


def check_values(info: EntityInfo, values: Mapping[str, object], /) -> None:
    """Refuse a value no commit may write.

    A fallback ID is for tests: written to a database it could meet one of another process
    (ADR-0002). And a constructor takes any value at run time, so one the type checkers did not
    stop is found here: the statement's casts would store ``1.9`` or ``True`` as an ``int``. A
    missing value (``None``) is left to the column's ``NOT NULL``.
    """
    for column in info.columns:
        value = values.get(column.name, _NOT_GIVEN)
        if value is None or value is _NOT_GIVEN:
            continue
        if value is UNSET or (isinstance(value, UUID) and is_fallback_id(value)):
            raise UsageError(
                f"a test-only ID reached a commit: {info.cls.__qualname__}.{'.'.join(column.path)}",
                entity=info.cls,
                field=".".join(column.path),
                hint="a stub, and an entity built outside a run, are for tests: load the row, or "
                "build the entity inside the use case",
            )
        cls = class_of(column.type)
        if not accepts(cls, value):
            raise _refused(info, column.path, cls, value)


def _refused(info: EntityInfo, path: tuple[str, ...], cls: type, value: object) -> UsageError:
    field = ".".join(path)
    return UsageError(
        f"{info.cls.__qualname__}.{field} {mismatch_message(cls, value)}",
        entity=info.cls,
        field=field,
        hint=mismatch_hint(cls, value),
    )
