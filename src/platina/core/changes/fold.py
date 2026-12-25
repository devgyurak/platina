"""Column operations as arithmetic: which overlap, what several amount to, what a row becomes.

An operation is identified by the column it writes, never by its equality: ``Order.count.to(1)``
and ``Order.count.to(1.0)`` are two writes of one column, so nothing here compares or hashes an
``Op`` or a value (the open question #9 left to #13). A whole embedded value overlaps with each of
its parts.
"""

from collections.abc import Iterable, Sequence
from typing import Any

from platina.core.changes.types import Op, build_op
from platina.core.expr.refs import ColumnRef
from platina.core.snapshot.shape import RowShape
from platina.core.snapshot.storage import UNSET


def overlapping(left: ColumnRef, right: ColumnRef, /) -> bool:
    """Whether two references of one row name the same column, or a value and a part of it."""
    if left.name != right.name:
        return False
    return left.part is None or right.part is None or overlapping(left.part, right.part)


def first_overlap(ops: Sequence[Op[Any]], /) -> ColumnRef | None:
    """The first column that ``ops`` write twice."""
    for index, op in enumerate(ops):
        if any(overlapping(op.ref, earlier.ref) for earlier in ops[:index]):
            return op.ref
    return None


def fold(earlier: Sequence[Op[Any]], later: Sequence[Op[Any]], /) -> tuple[Op[Any], ...]:
    """The operations that do to a row what ``earlier`` and then ``later`` do, each column once,
    in the order the columns were first written. ``later`` holds no overlap (one step)."""
    folded = list(earlier)
    for op in later:
        folded = _fold_one(folded, op)
    return tuple(folded)


def _fold_one(folded: list[Op[Any]], op: Op[Any]) -> list[Op[Any]]:
    met = [index for index, other in enumerate(folded) if overlapping(other.ref, op.ref)]
    if not met:
        return [*folded, op]
    first = folded[met[0]]
    if op.kind == "to" and (op.ref.part is None or first.ref == op.ref):
        # An assignment replaces whatever was written to the column or to its parts.
        merged = op
    elif first.ref == op.ref:
        merged = build_op(op.ref, first.kind, _plus(first.value, op.value))
    elif op.ref.part is not None and first.ref.part is None:
        # A part of a value that was assigned as a whole.
        merged = build_op(first.ref, "to", _with_part(first.value, op))
    else:
        raise TypeError(f"an increment of {op.ref!r} after a write of one of its parts")
    kept = [other for index, other in enumerate(folded) if index not in met[1:]]
    kept[met[0]] = merged
    return kept


def applied(
    values: tuple[object, ...], shape: RowShape, ops: Iterable[Op[Any]], /
) -> tuple[object, ...]:
    """``values`` after ``ops``. An increment of a column without a value (a stub was not given
    it) leaves it without one: reading it still says to pass it."""
    row = list(values)
    for op in ops:
        index = shape.names.index(op.ref.name)
        current = row[index]
        if op.ref.part is not None:
            row[index] = UNSET if current is UNSET else _with_part(current, op)
        elif op.kind == "to":
            row[index] = op.value
        else:
            row[index] = UNSET if current is UNSET else _plus(current, op.value)
    return tuple(row)


def _with_part(whole: Any, op: Op[Any]) -> object:
    """The embedded value ``whole`` with the part ``op`` names written."""
    part = op.ref.part
    if part is None:
        raise TypeError(f"{op.ref!r} names no part")
    fields: dict[str, Any] = {**vars(whole)}
    fields[part.name] = op.value if op.kind == "to" else _plus(fields[part.name], op.value)
    return type(whole)(**fields)


def _plus(left: Any, right: Any) -> object:
    return left + right
