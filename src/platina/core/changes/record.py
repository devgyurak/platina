"""What a ``Changes`` holds: row writes as frozen data, one per row, and the events (design 4.4).

A loaded row is identified by its class and key, whatever object holds it; a new row by the object
that was constructed, because it may have no key yet and two new rows may be equal by value.
"""

from dataclasses import dataclass, field
from typing import Any

from platina.core.changes.bound import Bound
from platina.core.changes.types import Op
from platina.core.expr.refs import RelationRef
from platina.core.snapshot.shape import shape_of
from platina.core.snapshot.storage import UNSET, LoadedRow, RefRow, ViewRow, state_of

type RowId = tuple[type[object], object]


@dataclass(frozen=True, slots=True, eq=False)
class ChildInsert:
    """``Order.items.add(item)``: ``values`` are the row to insert, with the root's key
    when the root has one: a stub may be built without."""

    relation: RelationRef
    item: object
    values: tuple[object, ...]


@dataclass(frozen=True, slots=True, eq=False)
class ChildUpdate:
    relation: RelationRef
    item: object
    ops: tuple[Op[Any], ...]


@dataclass(frozen=True, slots=True, eq=False)
class ChildDelete:
    relation: RelationRef
    item: object


type ChildWrite = ChildInsert | ChildUpdate | ChildDelete


@dataclass(frozen=True, slots=True, eq=False)
class RowUpdate:
    """Writes to a loaded row: its columns, its owned children, or both. It has at least one,
    and either increments the row's ``version`` once (design 4.4, 8.2)."""

    row: object
    ops: tuple[Op[Any], ...]
    children: tuple[ChildWrite, ...]


@dataclass(frozen=True, slots=True, eq=False)
class RowInsert:
    """``insert(entity, *children)``."""

    row: object
    children: tuple[ChildInsert, ...]


@dataclass(frozen=True, slots=True, eq=False)
class RowDelete:
    """``order.delete()``: the row and, for a root, every row of its owned relations, loaded or
    not (ADR-0010 proposal 6)."""

    row: object


type RowWrite = RowUpdate | RowInsert | RowDelete


@dataclass(frozen=True, slots=True)
class Returned:
    """What the step gives its caller besides the changes; the value may be ``None``."""

    value: object


@dataclass(frozen=True, slots=True, eq=False)
class Record:
    """The writes in the order their rows were first written, the events and what follows."""

    writes: tuple[RowWrite, ...] = ()
    events: tuple[object, ...] = ()
    settled: tuple[object, ...] = field(default=(), repr=False)
    """New rows that were added and then deleted within a chain: nothing is left to write, but
    they were not forgotten."""
    value: Returned | None = None
    after: tuple[Bound, ...] = ()
    """The use cases to run after the commit (``then``), in order."""


def row_id(entity: object, /) -> RowId:
    """How the row behind ``entity`` is told apart from others."""
    state = state_of(entity)
    row = state.cell.row if isinstance(state, ViewRow) else state
    if isinstance(row, RefRow):
        raise TypeError("a ref has no row")
    cls = type(entity)
    key = row.values[shape_of(cls).key]
    if isinstance(row, LoadedRow) and key is not UNSET:
        return cls, key
    held = row.token if isinstance(row, LoadedRow) and row.token is not None else entity
    return cls, _Object(held)


class _Object:
    """An object compared by identity; it keeps the object alive, so its ``id()`` stays its own."""

    __slots__ = ("_held",)

    def __init__(self, held: object, /) -> None:
        self._held = held

    def __eq__(self, other: object, /) -> bool:
        return isinstance(other, _Object) and self._held is other._held

    def __hash__(self) -> int:
        return id(self._held)


def child_id(write: ChildWrite, /) -> RowId:
    """The row a child write is about. A child added in this run is identified by its key once it
    has one, so a later step's snapshot of it is the same row."""
    if isinstance(write, ChildInsert):
        return inserted_id(write.item, write.values)
    return row_id(write.item)


def inserted_id(item: object, values: tuple[object, ...], /) -> RowId:
    """The identity of a new row: its key when the client generated it."""
    cls = type(item)
    key = values[shape_of(cls).key]
    return (cls, key) if key is not UNSET else (cls, _Object(item))


def write_id(write: RowWrite, /) -> RowId:
    if isinstance(write, RowInsert):
        row = state_of(write.row)
        if isinstance(row, (RefRow, ViewRow)):
            raise TypeError("only a new row is inserted")
        return inserted_id(write.row, row.values)
    return row_id(write.row)


def inserted_objects(record: Record, /) -> tuple[object, ...]:
    """Every constructed entity ``record`` accounts for."""
    found = list(record.settled)
    for write in record.writes:
        if isinstance(write, RowInsert):
            found.append(write.row)
        if not isinstance(write, RowDelete):
            found += [child.item for child in write.children if isinstance(child, ChildInsert)]
    return tuple(found)
