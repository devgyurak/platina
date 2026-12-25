"""The verbs of a step: ``.set``, ``.delete()``, ``insert``, ``emit`` and ``then`` (design 4.4, 4.6,
ADR-0010).

New, loaded and ref are states of one type, so a misuse of one is found here, at the call. A write
of an owned child goes through its root, which gives an added child its parent key: nothing is
written into the object the caller constructed (#76).
"""

from typing import Any, TypeGuard

from platina.core.changes.bound import Bound
from platina.core.changes.changes import Changes, changes_of
from platina.core.changes.join import children_together, reject_inserted_twice, together
from platina.core.changes.record import (
    ChildDelete,
    ChildInsert,
    ChildUpdate,
    ChildWrite,
    Record,
    RowDelete,
    RowInsert,
    RowUpdate,
)
from platina.core.changes.types import AddOp, Op, RelOp
from platina.core.errors import ChainClosed, MovedSnapshotAccess, UnloadedReference, UsageError
from platina.core.schema.types import is_entity_class, is_event_class
from platina.core.snapshot.moves import is_moved
from platina.core.snapshot.shape import RowShape, shape_of
from platina.core.snapshot.storage import UNSET, LoadedRow, NewRow, RefRow, ViewRow, state_of


def set_row(entity: object, ops: tuple[object, ...], /) -> Changes:
    """``order.set(*ops)``."""
    cls = type(entity)
    name = cls.__qualname__
    row = own_row(entity, f"{name}.set(...)")
    _reject_owned(cls, "set")
    if isinstance(row, NewRow):
        raise UsageError(
            f"{name}.set(...) was called on a new {name}",
            entity=cls,
            hint=f"pass the values to {name}(...), and owned children to "
            f"`insert({name.lower()}, ...)`; .set modifies a loaded row",
        )
    columns: list[Op[Any]] = []
    children: list[ChildWrite] = []
    for op in ops:
        if _is_column_op(op, cls):
            columns.append(op)
        elif _is_relation_op(op, cls):
            child = _child_write(op, row.values)
            if not isinstance(child, ChildUpdate) or child.ops:
                children.append(child)
        else:
            raise _not_an_operation(cls, op, "set")
    checked, written = together(cls, tuple(columns)), children_together(children)
    if not checked and not written:
        return Changes()
    return changes_of(Record((RowUpdate(entity, checked, written),)))


def _is_column_op(op: object, cls: type[object]) -> TypeGuard[Op[Any]]:
    return isinstance(op, Op) and op.ref.owner is cls


def _is_relation_op(op: object, cls: type[object]) -> TypeGuard[RelOp[Any]]:
    return isinstance(op, RelOp) and op.ref.owner is cls


def delete_row(entity: object, /) -> Changes:
    """``order.delete()``."""
    cls = type(entity)
    name = cls.__qualname__
    row = own_row(entity, f"{name}.delete()")
    _reject_owned(cls, "delete")
    if isinstance(row, NewRow):
        raise UsageError(
            f"{name}.delete() was called on a new {name}",
            entity=cls,
            hint="leave it out: a new row that is not inserted is never written",
        )
    return changes_of(Record((RowDelete(entity),)))


def insert[E](entity: E, /, *children: AddOp[E]) -> Changes:
    """Insert the new row ``entity``; for a new root, with its owned children:
    ``insert(t, Transfer.legs.add(leg), ...)``."""
    cls = type(entity)
    name = cls.__qualname__
    if not is_entity_class(cls):
        raise UsageError(
            f"insert(...) takes a new entity, not {name}", hint="`insert(Payment(...))`"
        )
    row = own_row(entity, f"insert({name.lower()})")
    _reject_owned(cls, "insert")
    if isinstance(row, LoadedRow):
        raise UsageError(
            f"insert(...) got a loaded {name}, which is a row already",
            entity=cls,
            hint=f"modify it with `{name.lower()}.set(...)`",
        )
    added: list[ChildInsert] = []
    for op in children:
        if not isinstance(op, AddOp) or op.ref.owner is not cls:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise _not_an_operation(cls, op, "insert")
        added.append(_added(op, row.values))
    record = Record((RowInsert(entity, tuple(added)),))
    reject_inserted_twice(record)
    return changes_of(record)


def emit(event: object, /) -> Changes:
    """Record a domain event, committed with the changes of the same step."""
    cls = type(event)
    if not is_event_class(cls):
        raise UsageError(
            f"emit(...) takes an event, not {cls.__qualname__}",
            hint="declare it: `@event(aggregate=lambda: OrderPaid.order_id)`",
        )
    return changes_of(Record(events=(event,)))


def then(bound: Bound, /) -> Changes:
    """Run another use case after these changes have committed, in a transaction of its own:
    ``then(issue_receipt.bind(order=Order.ref(order.id)))``. The call is stored with the changes, so
    it happens if and only if they commit; a worker (``platina work``) makes it. Two of them
    have no order between each other: let the first one end with ``then`` of the second."""
    if not isinstance(bound, Bound):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise UsageError(
            f"then(...) takes a bound use case, not {type(bound).__qualname__}",
            hint="`then(issue_receipt.bind(order=Order.ref(order.id)))`",
        )
    return changes_of(Record(after=(bound,)))


# --------------------------------------------------------------------------- children


def _child_write(op: RelOp[Any], root: tuple[object, ...]) -> ChildWrite:
    if op.kind == "add":
        return _added(op, root)
    cls = type(op.item)
    label = f"{op.ref.owner.__qualname__}.{op.ref.name}.{op.kind}(...)"
    row = own_row(op.item, label)
    if isinstance(row, NewRow):
        raise UsageError(
            f"{label} got a new {cls.__qualname__}",
            entity=cls,
            hint=f"add it with `{op.ref.owner.__qualname__}.{op.ref.name}.add(...)`, with its "
            "final values in the constructor",
        )
    shape, owner = shape_of(cls), shape_of(op.ref.owner)
    parent = _parent_index(shape, cls)
    if row.values[parent] is UNSET or row.values[parent] != root[owner.key]:
        raise UsageError(
            f"{label} got a {cls.__qualname__} of another {op.ref.owner.__qualname__}",
            entity=cls,
            field=shape.names[parent],
            hint=f"use a child of this {op.ref.owner.__qualname__}, e.g. one read from its "
            f"`{op.ref.name}`",
        )
    if op.kind == "remove":
        return ChildDelete(op.ref, op.item)
    return ChildUpdate(op.ref, op.item, together(cls, op.ops))


def _added(op: RelOp[Any], root: tuple[object, ...]) -> ChildInsert:
    cls = type(op.item)
    label = f"{op.ref.owner.__qualname__}.{op.ref.name}.add(...)"
    row = own_row(op.item, label)
    if isinstance(row, LoadedRow):
        raise UsageError(
            f"{label} got a loaded {cls.__qualname__}, which is a row already",
            entity=cls,
            hint=f"add a new {cls.__qualname__}(...): a child never moves to another parent",
        )
    parent = _parent_index(shape_of(cls), cls)
    key = root[shape_of(op.ref.owner).key]
    return ChildInsert(op.ref, op.item, (*row.values[:parent], key, *row.values[parent + 1 :]))


def _parent_index(shape: RowShape, cls: type[object]) -> int:
    if shape.parent is None:
        raise UsageError(
            f"{cls.__qualname__} has no parent_fk(), so no root owns it",
            entity=cls,
            hint="declare the key of the relation's child with `parent_fk(lambda: ...)`",
        )
    return shape.parent


# --------------------------------------------------------------------------- the receiver


def own_row(entity: object, action: str) -> NewRow | LoadedRow:
    """The row ``entity`` holds itself; a ref, a moved snapshot and a chain view have none to
    write."""
    cls = type(entity)
    name = cls.__name__.lower()
    if is_moved(entity):
        raise MovedSnapshotAccess(
            f"{action} was called on a snapshot of {cls.__qualname__} that chain moved",
            entity=cls,
            hint=f"write it in a step: `c.run(step, {name})` with the {name} returned by chain",
        )
    state = state_of(entity)
    if isinstance(state, RefRow):
        raise UnloadedReference(
            f"{action} was called on a ref. A ref is only a load request",
            entity=cls,
            hint=f"take the {cls.__qualname__} as a use case parameter so it is loaded",
        )
    if isinstance(state, ViewRow):
        closed = state.cell.closed
        raise (ChainClosed if closed else UsageError)(
            f"{action} was called on a {cls.__qualname__} of a chain "
            + ("after its block" if closed else "outside its steps"),
            entity=cls,
            hint=f"the write would not be part of c.changes: do it in a step, "
            f"`c.run(step, {name})`",
        )
    return state


def _reject_owned(cls: type[object], verb: str) -> None:
    shape = shape_of(cls)
    if shape.parent is None:
        return
    parent = shape.parent_class() if shape.parent_class is not None else None
    root = parent.__qualname__ if isinstance(parent, type) else "its root"
    operation = {"set": "update", "delete": "remove", "insert": "add"}[verb]
    raise UsageError(
        f"{cls.__qualname__} is an owned child of {root}, so it is written through {root}",
        entity=cls,
        hint=f"use {operation}(...) of the {root} relation that owns it, inside "
        + ("`insert(...)` or `.set(...)`" if verb == "insert" else "`.set(...)`")
        + f" of the {root}",
    )


def _not_an_operation(cls: type[object], op: object, verb: str) -> UsageError:
    name = cls.__qualname__
    if isinstance(op, (Op, RelOp)):
        ref = op.ref
        found = f"an operation on {ref.owner.__qualname__}.{ref.name}"
    else:
        found = f"a {type(op).__qualname__}"
    hint = (
        f"insert(...) takes the new children of a {name}: `{name}.<owned relation>.add(...)`"
        if verb == "insert"
        else f"pass operations on {name}: `{name}.<column>.to(...)`"
    )
    return UsageError(
        f"{verb}(...) of a {name} got {found}",
        entity=cls,
        hint=hint,
    )
