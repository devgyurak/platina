"""References to declared fields, the only form in which values below ``model`` name them.

An AST node or an operation holds a :class:`ColumnRef`, never the ``Column`` object of a class
access: ``Column`` compares by building predicates, so a frozen dataclass holding one would call
``Column.__eq__`` from its own ``__eq__`` (ADR-0012 point 4). A relation operation holds a
:class:`RelationRef` the same way; the two are distinct types, so a relation is never taken for a
column (#9, 2026-11-30).
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ColumnRef:
    """The field ``name`` declared on ``owner`` (``ColumnRef(Money, "amount")``).

    A path into an embedded value nests the value's field as ``part``:
    ``Order.total.path(Money.amount)`` is ``ColumnRef(Order, "total", ColumnRef(Money, "amount"))``,
    so the owner stays the entity and equality and hash stay structural (#9, 2026-11-30).
    """

    owner: type[object]
    name: str
    part: ColumnRef | None = None


@dataclass(frozen=True, slots=True)
class RelationRef:
    """The relation ``name`` declared on ``owner`` (``RelationRef(Order, "items")``)."""

    owner: type[object]
    name: str


def field_path(ref: ColumnRef, /) -> str:
    """``"total.amount"`` for ``Order.total.path(Money.amount)``, the field's name otherwise."""
    return ref.name if ref.part is None else f"{ref.name}.{field_path(ref.part)}"
