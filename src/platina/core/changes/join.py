"""How writes combine: side by side within one step, one after the other in a ``chain``.

:func:`joined` is ``+``. The parts of one step were computed from the same snapshots, so two writes
of one field have no order that decides which wins: ``ConflictingWrites``.

:func:`then` is a later step of a chain. It saw what the earlier ones did, so its write follows
theirs, and the two become one write relative to the original row (design 4.6).
"""

from collections.abc import Iterable
from typing import Any

from platina.core.changes.fold import applied, first_overlap, fold
from platina.core.changes.record import (
    ChildDelete,
    ChildInsert,
    ChildUpdate,
    ChildWrite,
    Record,
    RowDelete,
    RowId,
    RowInsert,
    RowUpdate,
    RowWrite,
    child_id,
    inserted_objects,
    write_id,
)
from platina.core.changes.types import Op
from platina.core.errors import ConflictingWrites, UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.snapshot.shape import shape_of

_IN_ONE_STEP = "write each row and field once in a step; to build on an earlier write, use `chain`"


# --------------------------------------------------------------------------- within one step


def joined(left: Record, right: Record, /) -> Record:
    """The changes of one step, collected with ``+``."""
    writes = {write_id(write): write for write in left.writes}
    for write in right.writes:
        key = write_id(write)
        met = writes.get(key)
        writes[key] = write if met is None else _beside(met, write)
    if left.value is not None and right.value is not None:
        raise ConflictingWrites(
            "one step returns two values", hint="call `.returning(...)` once, on the whole result"
        )
    record = Record(
        tuple(writes.values()),
        left.events + right.events,
        left.settled + right.settled,
        left.value or right.value,
        left.after + right.after,
    )
    reject_inserted_twice(record)
    return record


def _beside(left: RowWrite, right: RowWrite) -> RowWrite:
    if isinstance(left, RowUpdate) and isinstance(right, RowUpdate):
        return RowUpdate(
            left.row,
            together(type(left.row), (*left.ops, *right.ops)),
            children_together((*left.children, *right.children)),
        )
    cls = type(left.row)
    verbs = sorted({_verb(left), _verb(right)})
    what = f"{verbs[0]} twice" if len(verbs) == 1 else " and ".join(verbs)
    raise ConflictingWrites(
        f"one {cls.__qualname__} is {what} in one step", entity=cls, hint=_IN_ONE_STEP
    )


def _verb(write: RowWrite) -> str:
    match write:
        case RowDelete():
            return "deleted"
        case RowInsert():
            return "inserted"
        case RowUpdate():
            return "written with .set"


def together(cls: type[object], ops: tuple[Op[Any], ...], /) -> tuple[Op[Any], ...]:
    """``ops`` of one row in one step, none of which may write a field twice."""
    met = first_overlap(ops)
    if met is None:
        return ops
    raise ConflictingWrites(
        f"{_label(met)} is written twice in one step",
        entity=cls,
        field=met.name,
        hint=_IN_ONE_STEP,
    )


def children_together(children: Iterable[ChildWrite], /) -> tuple[ChildWrite, ...]:
    """The writes of one root's children in one step, one per child."""
    kept: dict[RowId, ChildWrite] = {}
    for write in children:
        key = child_id(write)
        met = kept.get(key)
        if met is None:
            kept[key] = write
        elif isinstance(met, ChildUpdate) and isinstance(write, ChildUpdate):
            ops = together(type(write.item), (*met.ops, *write.ops))
            kept[key] = ChildUpdate(met.relation, met.item, ops)
        else:
            raise _child_twice(write)
    return tuple(kept.values())


def _child_twice(write: ChildWrite) -> ConflictingWrites:
    cls = type(write.item)
    relation = f"{write.relation.owner.__qualname__}.{write.relation.name}"
    return ConflictingWrites(
        f"one {cls.__qualname__} is written twice through {relation} in one step",
        entity=cls,
        hint=_IN_ONE_STEP,
    )


def reject_inserted_twice(record: Record, /) -> None:
    """One new entity is one row, whether it is inserted or added to a root (ADR-0010, #76)."""
    seen: set[int] = set()
    for entity in inserted_objects(record):
        if id(entity) in seen:
            cls = type(entity)
            raise ConflictingWrites(
                f"one new {cls.__qualname__} is inserted twice",
                entity=cls,
                hint=f"build a second {cls.__qualname__}(...) for a second row",
            )
        seen.add(id(entity))


# --------------------------------------------------------------------------- step after step


def then(
    earlier: RowWrite | None, later: RowWrite, /
) -> tuple[RowWrite | None, tuple[object, ...]]:
    """One write that does what both do, ``None`` when nothing is left, and the new children that
    were added and are now not written."""
    if earlier is None:
        return later, ()
    if isinstance(earlier, RowDelete):
        raise already_deleted(type(later.row))
    if isinstance(later, RowDelete) and isinstance(earlier, RowUpdate):
        added = [child.item for child in earlier.children if isinstance(child, ChildInsert)]
        return RowDelete(earlier.row), tuple(added)
    if isinstance(earlier, RowUpdate) and isinstance(later, RowUpdate):
        children, settled = _children_then(earlier.children, later.children)
        ops = fold(earlier.ops, later.ops)
        merged = RowUpdate(earlier.row, ops, children) if ops or children else None
        return merged, settled
    raise ConflictingWrites(
        f"one new {type(later.row).__qualname__} is inserted twice",
        entity=type(later.row),
        hint=f"build a second {type(later.row).__qualname__}(...) for a second row",
    )


def _children_then(
    earlier: tuple[ChildWrite, ...], later: tuple[ChildWrite, ...]
) -> tuple[tuple[ChildWrite, ...], tuple[object, ...]]:
    kept = {child_id(write): write for write in earlier}
    settled: list[object] = []
    for write in later:
        key = child_id(write)
        met = kept.get(key)
        match met, write:
            case None, _:
                kept[key] = write
            case ChildDelete(), _:
                raise already_deleted(type(write.item))
            case ChildInsert(relation, item, values), ChildUpdate(_, _, ops):
                kept[key] = ChildInsert(relation, item, applied(values, shape_of(type(item)), ops))
            case ChildInsert(_, item, _), ChildDelete():
                del kept[key]
                settled.append(item)
            case ChildUpdate(relation, item, ops), ChildUpdate(_, _, more):
                kept[key] = ChildUpdate(relation, item, fold(ops, more))
            case ChildUpdate(relation, item, _), ChildDelete():
                kept[key] = ChildDelete(relation, item)
            case _:
                raise _child_twice(write)
    return tuple(kept.values()), tuple(settled)


def already_deleted(cls: type[object], /) -> UsageError:
    return UsageError(
        f"a {cls.__qualname__} that an earlier step of the chain deleted is written",
        entity=cls,
        hint="write it before it is deleted, or do not delete it",
    )


def _label(ref: ColumnRef) -> str:
    path = ref.name if ref.part is None else f"{ref.name}.{ref.part.name}"
    return f"{ref.owner.__qualname__}.{path}"
