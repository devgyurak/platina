"""References to declared fields, the only form in which values below ``model`` name them.

An AST node or an operation holds a :class:`ColumnRef`, never the ``Column`` object of a class
access: ``Column`` compares by building predicates, so a frozen dataclass holding one would call
``Column.__eq__`` from its own ``__eq__`` (ADR-0012 point 4).
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ColumnRef:
    """The field ``name`` declared on ``owner`` (``ColumnRef(Money, "amount")``)."""

    owner: type[object]
    name: str
