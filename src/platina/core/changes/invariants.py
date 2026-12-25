"""Running ``@invariant`` methods on what a step wrote (ADR-0016).

When a step returns, each row it inserted or updated is checked in the state the step leaves it in:
an inserted row against all its invariants, an updated one against those whose ``fields=`` name a
column that was written. The method sees a copy of the row that holds only the columns it names
and the keys, so an invariant that depends on something a write would not check again fails the
first time it runs.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from platina.core.changes.fold import applied, overlapping
from platina.core.changes.record import ChildDelete, ChildInsert, Record, RowDelete, RowInsert
from platina.core.changes.types import Op
from platina.core.errors import InvariantViolation, UsageError
from platina.core.expr.refs import ColumnRef, field_path
from platina.core.snapshot.shape import InvariantShape, shape_of
from platina.core.snapshot.storage import Hidden, LoadedRow, NewRow, instance_of, state_of


@dataclass(frozen=True, slots=True, eq=False)
class _Written:
    """A row after the step. ``ops`` is ``None`` for an inserted one: every column is written."""

    cls: type[object]
    values: tuple[object, ...]
    ops: tuple[Op[Any], ...] | None
    stub: frozenset[str] | None = None


def check_invariants(step: str, usecase: str | None, record: Record, /) -> None:
    """Raise ``InvariantViolation`` for the first invariant a written row breaks; what the method
    itself raises passes through."""
    for row in _written(record):
        for invariant in shape_of(row.cls).invariants:
            fields = invariant.fields()
            if row.ops is None or any(overlapping(op.ref, ref) for op in row.ops for ref in fields):
                _check(step, usecase, row, invariant, fields)


def _written(record: Record) -> Iterator[_Written]:
    for write in record.writes:
        if isinstance(write, RowDelete):
            continue
        if isinstance(write, RowInsert):
            yield _Written(type(write.row), _row(write.row).values, None)
        elif write.ops:
            yield _updated(write.row, write.ops)
        for child in write.children:
            if isinstance(child, ChildInsert):
                yield _Written(type(child.item), child.values, None)
            elif not isinstance(child, ChildDelete):
                yield _updated(child.item, child.ops)


def _updated(entity: object, ops: tuple[Op[Any], ...]) -> _Written:
    cls, row = type(entity), _row(entity)
    stub = row.stub if isinstance(row, LoadedRow) else None
    return _Written(cls, applied(row.values, shape_of(cls), ops), ops, stub)


def _row(entity: object) -> NewRow | LoadedRow:
    state = state_of(entity)
    if not isinstance(state, (NewRow, LoadedRow)):
        raise TypeError("a written entity is a new or a loaded row")
    return state


def _check(
    step: str,
    usecase: str | None,
    row: _Written,
    invariant: InvariantShape,
    fields: tuple[ColumnRef, ...],
) -> None:
    cls, name = row.cls, invariant.name
    hidden = Hidden(f"{cls.__qualname__}.{name}", step, usecase, invariant.location)
    kept: object = getattr(_seen(row, fields, hidden), name)()
    if kept is True:
        return
    named = ", ".join(f"{cls.__qualname__}.{field_path(ref)}" for ref in fields)
    details = (("Step", step), ("Fields", named))
    if kept is not False:
        raise UsageError(
            f"{cls.__qualname__}.{name}, an @invariant, returned {type(kept).__qualname__}, "
            "not a bool",
            usecase=usecase,
            entity=cls,
            field=name,
            location=invariant.location,
            details=details,
            hint="return True when the row is valid, and False (or raise) when it is not",
        )
    raise InvariantViolation(
        f"{cls.__qualname__} breaks its invariant {name}",
        invariant=name,
        usecase=usecase,
        entity=cls,
        location=invariant.location,
        details=details,
    )


def _seen(row: _Written, fields: tuple[ColumnRef, ...], hidden: Hidden) -> object:
    """The row as the invariant sees it: the columns it names, the parent's key, and the key unless
    the database makes it: a rule that reads one could never pass for a new row."""
    shape = shape_of(row.cls)
    visible = {ref.name for ref in fields}
    if not shape.identity:
        visible.add(shape.key_name)
    if shape.parent is not None:
        visible.add(shape.names[shape.parent])
    values = tuple(
        value if name in visible else hidden
        for name, value in zip(shape.names, row.values, strict=True)
    )
    relations = dict.fromkeys(shape.relations, hidden)
    return instance_of(row.cls, LoadedRow(values, relations, stub=row.stub))
