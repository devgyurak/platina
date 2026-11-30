"""The change types the declarations name (design 4.3-4.4, ADR-0010), declared before they work.

``Entity.set`` / ``delete`` / ``where`` have their final signatures now (#9), so the types they
name exist. An ``Op`` is built by ``Column.to()`` / ``Column.add()`` (#9) and by nothing public;
#13 gives ``Op`` / ``RelOp`` / ``Changes`` their meaning (``.set``, ``+``, the final diff) and #83
``RowSet``'s. Variance is declared, not
inferred (spike 0009), and pinned by type tests: ``Op`` covariant in its owner (ADR-0004 Decision
3), ``RelOp`` and ``RowSet`` invariant.
"""

from dataclasses import dataclass
from typing import Any, Generic, Literal, Never, TypeVar

from platina.core.expr.refs import ColumnRef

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
    (``1 == 1.0 == Decimal(1)``), and hashable when the value is; what #13's diff needs from that
    is #13's. Only ``Column.to()`` / ``Column.add()`` build one, through :func:`build_op`, after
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


class RelOp(Generic[_O]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """An operation on the owned children of a row of ``O`` (``Order.items.add(item)``).

    Invariant: with a covariant owner both checkers accepted another entity's operation in
    ``insert`` (spike 0007 F11). Not an ``Op``, so a set change rejects it by type.
    """

    __slots__ = ()


class RowSet(Generic[_E]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """The rows of ``E`` that match (``Order.where(...)``, ADR-0011); built from #83 on."""

    __slots__ = ()


class Changes:
    """What a use case returns: the changes of one step, as data (design 4.4); built from #13 on."""

    __slots__ = ()
