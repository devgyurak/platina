"""The expression AST: ``Node`` and the nodes built so far (design 10.6).

``Node`` is the base of AST nodes; the AST of #10 grows below it. It is not the operand marker
``Expr`` (``operand``): a node's fields hold nodes or ``ColumnRef``s, never a ``Column``
(ADR-0012 point 4). ``server_now()`` builds a node and reads no clock: the database evaluates it
(``DEFAULT now()``).
"""

from dataclasses import dataclass
from typing import Literal

from platina.core.expr.refs import ColumnRef


class Node:
    """A node of the expression AST (``column(server_default=...)`` takes one)."""

    __slots__ = ()


@dataclass(frozen=True)
class ServerNow(Node):
    """The database's current time as a column's server default."""

    # Slotted by hand rather than ``slots=True``: on CPython 3.14.4 setting an undeclared
    # attribute on a ``slots=True`` frozen dataclass raised ``TypeError`` instead of
    # ``FrozenInstanceError`` (observed on 3.14.4; 3.14.6 and later behave normally). The write
    # is rejected either way; which patch releases are supported is the maintainer's decision.
    __slots__ = ()


def server_now() -> Node:
    """``column(server_default=server_now())``: the row gets the database's time on insert."""
    return ServerNow()


type CompareOp = Literal["eq", "ne", "lt", "le", "gt", "ge"]
"""The six comparisons; a reflected one (``5 < Order.count``) is Python's call of the column's
reflected operator, so the column is always on the left (``gt``)."""


@dataclass(frozen=True, slots=True)
class Param(Node):
    """A value bound into the AST (``Order.count == 5``: ``Param(5)``); equal and hashed by the
    value, so an unhashable value makes the node unhashable, and ``Param(1) == Param(1.0)``. Until
    the type mapping (#9's registry part) limits the column types, a value of a mutable class is
    held as given, so the node is frozen but its value may not be."""

    value: object


@dataclass(frozen=True, slots=True)
class Compare(Node):
    """``left <op> right``: a column against a value or another column (design 8.2)."""

    op: CompareOp
    left: ColumnRef
    right: ColumnRef | Param


@dataclass(frozen=True, slots=True)
class IsNull(Node):
    """``Order.paid_at.is_null()`` (``negated``: ``is_not_null()``)."""

    ref: ColumnRef
    negated: bool


@dataclass(frozen=True, slots=True)
class InValues(Node):
    """``Order.status.in_(PAID, SHIPPED)``, values in the order given; no values is a predicate
    that is always false (``in_(*[])``, maintainer 2026-12-01)."""

    ref: ColumnRef
    values: tuple[Param, ...]
