"""What a test asks a ``StepResult``: which columns of a row were written, which rows were inserted
or deleted (design 4.12, #27).

A loaded row is found by its class and key, so any snapshot of it does: the one passed to the use
case, one of its children, or a chain view.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from platina.core.changes.fold import overlapping
from platina.core.changes.record import (
    ChildDelete,
    ChildInsert,
    ChildUpdate,
    Record,
    RowDelete,
    RowId,
    RowInsert,
    RowUpdate,
    row_id,
)
from platina.core.changes.types import Op
from platina.core.errors import UsageError
from platina.core.expr.operand import Expr
from platina.core.expr.refs import ColumnRef
from platina.core.snapshot.shape import shape_of
from platina.core.snapshot.storage import (
    UNSET,
    LoadedRow,
    NewRow,
    RefRow,
    ViewRow,
    instance_of,
    state_of,
)

_E = TypeVar("_E")


@dataclass(frozen=True, slots=True)
class Add:
    """An increment, as ``r.updated(...)`` shows it: ``== Add(1)`` for ``Coupon.used.add(1)``.
    The database adds it to the value the row then has."""

    amount: object


class Updated(Generic[_E]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """The columns of one row that a step wrote. False when it wrote none."""

    __slots__ = ("_cls", "_ops")

    def __init__(self, cls: type[object], ops: tuple[Op[Any], ...], /) -> None:
        self._cls = cls
        self._ops = ops

    @property
    def operations(self) -> list[Op[_E]]:
        """Every write of the row, in the order its columns were first written: to compare all of
        them with ``[Order.status.to(PAID), ...]``."""
        return list(self._ops)

    def __getitem__(self, column: Expr[_E], /) -> object:
        """The new value of ``column``, or an ``Add``. A part of a value that was written as a
        whole is read from it."""
        ref = self._ref_of(column)
        for op in self._ops:
            if op.ref == ref:
                return op.value if op.kind == "to" else Add(op.value)
            if op.ref.part is None and op.ref.name == ref.name:
                return _part(op.value, ref)
        raise UsageError(
            f"{_label(ref)} was not written",
            entity=self._cls,
            field=ref.name,
            details=(("Written", repr(self)),),
        )

    def __contains__(self, column: Expr[_E], /) -> bool:
        """Whether the step wrote ``column``, or a part of it."""
        ref = self._ref_of(column)
        return any(overlapping(op.ref, ref) for op in self._ops)

    def _ref_of(self, column: object) -> ColumnRef:
        ref = _ref_of(column)
        if ref.owner is not self._cls:
            raise UsageError(
                f"{_label(ref)} is not a column of {self._cls.__qualname__}, whose row was asked "
                "about",
                entity=self._cls,
            )
        return ref

    def __len__(self) -> int:
        return len(self._ops)

    def __repr__(self) -> str:
        if not self._ops:
            return f"nothing of {self._cls.__qualname__}"
        return ", ".join(f"{_label(op.ref)}.{op.kind}({op.value!r})" for op in self._ops)


def updated(record: Record, entity: object, /) -> Updated[Any]:
    wanted = _id_of(entity, "updated")
    for write in record.writes:
        if isinstance(write, RowUpdate):
            if row_id(write.row) == wanted:
                return Updated(type(entity), write.ops)
            for child in write.children:
                if isinstance(child, ChildUpdate) and row_id(child.item) == wanted:
                    return Updated(type(entity), child.ops)
    return Updated(type(entity), ())


def inserted(record: Record, cls: type[object], /) -> list[Any]:
    """The new rows as they are written, a child with its root's key."""
    return [instance_of(cls, NewRow(values)) for item, values in _new(record) if type(item) is cls]


def _new(record: Record) -> Iterator[tuple[object, tuple[object, ...]]]:
    for write in record.writes:
        if isinstance(write, RowDelete):
            continue
        if isinstance(write, RowInsert):
            state = state_of(write.row)
            assert isinstance(state, NewRow)
            yield write.row, state.values
        for child in write.children:
            if isinstance(child, ChildInsert):
                yield child.item, child.values


def removed(record: Record, entity: object, /) -> bool:
    wanted = _id_of(entity, "removed")
    if any(row_id(gone) == wanted for gone in _gone(record)):
        return True
    return any(_owns(write.row, entity) for write in record.writes if isinstance(write, RowDelete))


def _owns(root: object, entity: object) -> bool:
    """Whether ``entity``, which was loaded apart from ``root``, is one of the rows it owns."""
    shape = shape_of(type(entity))
    if shape.parent is None or shape.parent_class is None:
        return False
    if shape.parent_class() is not type(root):
        return False
    parent = _row(entity).values[shape.parent]
    if parent is UNSET:
        cls, field = type(entity).__qualname__, shape.names[shape.parent]
        raise UsageError(
            f"r.removed(...) cannot tell whether the deleted {type(root).__qualname__} owns this "
            f"{cls}: its {field} is not known",
            entity=type(entity),
            field=field,
            hint=f"ask with the row its root holds, or give the stub its root's key: "
            f"`{cls}.stub({field}=...)`",
        )
    return parent == _row(root).values[shape_of(type(root)).key]


def _row(entity: object) -> LoadedRow:
    state = state_of(entity)
    row = state.cell.row if isinstance(state, ViewRow) else state
    assert isinstance(row, LoadedRow)
    return row


def _gone(record: Record) -> Iterator[object]:
    """The deleted rows a snapshot was loaded of: a root takes its loaded children with it."""
    for write in record.writes:
        if isinstance(write, RowDelete):
            yield write.row
            yield from _owned(write.row)
        elif isinstance(write, RowUpdate):
            for child in write.children:
                if isinstance(child, ChildDelete):
                    yield child.item


def _owned(root: object) -> Iterator[object]:
    row = _row(root)
    for name, relation in shape_of(type(root)).relations.items():
        children = row.relations.get(name)
        if relation.owned and isinstance(children, tuple):
            yield from children


def written(record: Record, /) -> list[object]:
    """Every row a step writes, a root before its children."""
    found: list[object] = []
    for write in record.writes:
        found.append(write.row)
        if not isinstance(write, RowDelete):
            found += [
                instance_of(type(child.item), NewRow(child.values))
                if isinstance(child, ChildInsert)
                else child.item
                for child in write.children
            ]
    return found


def _id_of(entity: object, question: str) -> RowId:
    """The row the test asks about."""
    cls = type(entity)
    try:
        state = state_of(entity)
    except AttributeError as error:
        raise UsageError(
            f"r.{question}(...) takes a row the step was given, not {cls.__qualname__}",
            hint=f"`r.{question}(order)`; for new rows, `r.inserted(Order)`",
        ) from error
    if isinstance(state, (RefRow, NewRow)):
        kind = "a ref" if isinstance(state, RefRow) else "a new row"
        raise UsageError(
            f"r.{question}(...) takes a loaded row, and this {cls.__qualname__} is {kind}",
            entity=cls,
            hint=f"pass the stub the step was given; new rows are in `r.inserted({cls.__name__})`",
        )
    return row_id(entity)


def _ref_of(column: object) -> ColumnRef:
    ref = getattr(column, "__platina_ref__", None)
    if isinstance(ref, ColumnRef):
        return ref
    raise UsageError(
        f"a write is looked up by column, not by {type(column).__qualname__}",
        hint="`r.updated(order)[Order.status]`",
    )


def _part(whole: object, ref: ColumnRef) -> object:
    part = ref.part
    return whole if part is None or whole is None else _part(getattr(whole, part.name), part)


def _label(ref: ColumnRef) -> str:
    path = ref.name if ref.part is None else f"{ref.name}.{ref.part.name}"
    return f"{ref.owner.__qualname__}.{path}"
