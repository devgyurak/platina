"""The change types the declarations name (design 4.3-4.4, ADR-0010, ADR-0011).

An ``Op`` is built by ``Column.to()`` / ``Column.add()`` (#9) and by nothing public;
a ``RelOp`` / ``AddOp`` is built by ``OwnedRelation.add`` / ``remove`` / ``update`` (#9). ``fold``
and ``writes`` give them their meaning. Variance is declared, not inferred (spike 0009), and pinned by type tests: ``Op``
covariant in its owner (ADR-0004 Decision 3), ``RelOp`` / ``AddOp`` and ``RowSet`` invariant.
"""

from dataclasses import dataclass
from typing import Any, Generic, Literal, Never, TypeIs, TypeVar, overload

from platina.core.errors import UsageError
from platina.core.expr.nodes import Node, columns_read, conjunction
from platina.core.expr.pred import Pred
from platina.core.expr.refs import ColumnRef, RelationRef

_O_co = TypeVar("_O_co", covariant=True)
_O = TypeVar("_O")
_E = TypeVar("_E")


type OpKind = Literal["to", "add"]
"""``"to"`` assigns ``value``; ``"add"`` increments the column by it."""


@dataclass(frozen=True, slots=True, init=False)
class Op(Generic[_O_co]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """A field operation on a row of ``O``: ``Order.status.to(PAID)``, ``Order.stock.add(-1)``.

    Holds the field's ``ColumnRef`` (nested for a path), never the ``Column`` (ADR-0012 point 4).
    Two ops are equal when their ref, kind and value are, by Python's equality of the value
    (``1 == 1.0 == Decimal(1)``), and hashable when the value is. Nothing in the core relies on
    that: two writes meet when they name the same column, whatever their values (``fold``). Only ``Column.to()`` / ``Column.add()`` build one, through :func:`build_op`, after
    checking what may be written (#9 decisions 3, 4 and 6); ``Op(...)`` is a type error and a
    ``TypeError``.
    """

    ref: ColumnRef
    kind: OpKind
    value: object

    def __init__(self, never: Never, /) -> None:
        """Typed with ``Never`` so that ``Op()`` and ``Op(...)`` are type errors, like ``Entity()``."""
        raise TypeError("Op has no public constructor; Column.to() and Column.add() build one")


def build_op(ref: ColumnRef, kind: OpKind, value: object, /) -> Op[Any]:
    """The core's constructor of an ``Op``: ``Column.to()`` and ``Column.add()`` call it."""
    op_class: type[Op[Any]] = Op
    op = object.__new__(op_class)
    object.__setattr__(op, "ref", ref)
    object.__setattr__(op, "kind", kind)
    object.__setattr__(op, "value", value)
    return op


type RelOpKind = Literal["add", "remove", "update"]
"""``"add"`` a new child, ``"remove"`` a loaded one, ``"update"`` one with column operations."""


@dataclass(frozen=True, slots=True, init=False, eq=False)
class RelOp(Generic[_O]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """An operation on the owned children of a row of ``O`` (``Order.items.remove(item)``).

    Invariant: with a covariant owner both checkers accepted another entity's operation in
    ``insert`` (spike 0007 F11). Not an ``Op``, so a set change rejects it by type. Holds the
    relation's ``RelationRef``, the child and, for ``update``, the child's column operations.

    Equal and hashed by identity (maintainer, 2026-11-30): new rows are identified by identity, two
    distinct children may be equal by value, and a new child with an ``identity`` key has no hash.
    The core compares the child a write is about, never the operation, so a copy of an operation
    is one more write of the same child (``ConflictingWrites``). Only ``OwnedRelation`` builds one, through
    :func:`build_rel_op`; ``RelOp(...)`` is a type error and a ``TypeError``.
    """

    ref: RelationRef
    kind: RelOpKind
    item: object
    ops: tuple[Op[object], ...]

    def __init__(self, never: Never, /) -> None:
        """Typed with ``Never`` so that ``RelOp(...)`` is a type error, like ``Op(...)``."""
        raise TypeError(
            "RelOp has no public constructor; OwnedRelation.add / remove / update build one"
        )


@dataclass(frozen=True, slots=True, init=False, eq=False)
class AddOp(RelOp[_O]):
    """``Order.items.add(item)``: the relation operation that adds a new child, and the only one
    ``insert(root, *children)`` takes (ADR-0010, #13)."""


@overload
def build_rel_op(
    ref: RelationRef, kind: Literal["add"], item: object, ops: tuple[Op[object], ...], /
) -> AddOp[Any]: ...
@overload
def build_rel_op(
    ref: RelationRef,
    kind: Literal["remove", "update"],
    item: object,
    ops: tuple[Op[object], ...],
    /,
) -> RelOp[Any]: ...
def build_rel_op(
    ref: RelationRef, kind: RelOpKind, item: object, ops: tuple[Op[object], ...], /
) -> RelOp[Any]:
    """The core's constructor of a relation operation: an ``AddOp`` for ``"add"``."""
    add_class: type[AddOp[Any]] = AddOp
    rel_class: type[RelOp[Any]] = RelOp
    op = object.__new__(add_class if kind == "add" else rel_class)
    object.__setattr__(op, "ref", ref)
    object.__setattr__(op, "kind", kind)
    object.__setattr__(op, "item", item)
    object.__setattr__(op, "ops", ops)
    return op


@dataclass(frozen=True, slots=True, init=False)
class RowSet(Generic[_E]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """The rows of ``E`` that match (``Order.where(...)``): what a ``Load.after`` function returns to
    load them (ADR-0011). It is a description: nothing is read until the run loads it.

    Equal and hashed by its entity and its predicates in the order written, like ``Pred``, so a test
    compares what a function returned with ``==``."""

    entity: type[object]
    where: Node

    def __init__(self, never: Never, /) -> None:
        """Typed with ``Never`` so that ``RowSet(...)`` is a type error, like ``Op(...)``."""
        raise TypeError("RowSet has no public constructor; Entity.where(...) builds one")

    def __bool__(self) -> bool:
        raise UsageError(
            f"{self.entity.__qualname__}.where(...) has no truth value: its rows are not loaded",
            entity=self.entity,
            hint="return it from a `Load.after` function; the use case gets the rows",
        )


def build_row_set(entity: type[object], preds: tuple[object, ...], /) -> RowSet[Any]:
    """The core's constructor of a row set; ``preds`` is what ``Entity.where`` got."""
    label = f"{entity.__qualname__}.where(...)"
    if not preds:
        raise UsageError(
            f"{label} got no predicate",
            entity=entity,
            hint="an unpacked list was empty; return early, or write the condition of every row",
        )
    for pred in preds:
        if not _is_pred(pred):
            raise UsageError(
                f"{label} takes predicates, not {type(pred).__qualname__}",
                entity=entity,
                hint="compare a column of the entity: `Order.where(Order.count > 0)`",
            )
        for ref in columns_read(pred.node):
            if ref.owner is not entity:
                raise UsageError(
                    f"{label} got a predicate over {ref.owner.__qualname__}.{ref.name}",
                    entity=entity,
                    hint=f"compare a column of {entity.__qualname__} with the value of the loaded "
                    "row (`Item.order_id == order.id`)",
                )
    row_set_class: type[RowSet[Any]] = RowSet
    found = object.__new__(row_set_class)
    object.__setattr__(found, "entity", entity)
    object.__setattr__(found, "where", conjunction([one.node for one in preds if _is_pred(one)]))
    return found


# Takes ``object`` on purpose: it guards callers the types did not stop.
def _is_pred(value: object) -> TypeIs[Pred[Any]]:
    return isinstance(value, Pred)


type SetOp[O] = Op[O] | RelOp[O]
"""What ``.set`` takes: a list that collects both kinds for one ``.set`` is
``list[SetOp[Order]]`` (ADR-0010 proposal 8; without the annotation mypy infers ``object``)."""
