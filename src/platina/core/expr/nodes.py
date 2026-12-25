"""The expression AST: ``Node`` and the nodes built so far (design 10.6).

``Node`` is the base of AST nodes. It is not the operand marker ``Expr`` (``operand``): a node's
fields hold nodes or ``ColumnRef``s, never a ``Column`` (ADR-0012 point 4). ``server_now()``
builds a node and reads no clock: the database evaluates it (``DEFAULT now()``). It is a server
default only: the comparisons take no node, so a predicate reads the time from ``Now``.

**The node rules.** A node is a ``frozen=True, slots=True`` dataclass deriving from ``Node``. Its
fields hold nodes, tuples of nodes and constants that belong to the statement's text (a
``ColumnRef`` or ``RelationRef``, a ``Literal`` name or other ``str``, ``bytes``, an ``int``, a
``bool``, an enum member, a class, ``None``; no ``float`` and nothing else); every value to bind is
a ``Param``. A node that follows them compares and hashes by structure and takes part in the
compile cache (``cache_key.split``, which rejects a field that breaks them) without registering
anything.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Literal

from platina.core.expr.refs import ColumnRef


class Node:
    """A node of the expression AST (``column(server_default=...)`` takes one)."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class ServerNow(Node):
    """The database's current time as a column's server default."""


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


@dataclass(frozen=True, slots=True)
class And(Node):
    """Every part is true; no parts is true (``where(a, b)``; :func:`conjunction` builds one)."""

    parts: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Or(Node):
    """At least one part is true; no parts is false."""

    parts: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Not(Node):
    """``NOT part``: unknown (``NULL``) stays unknown, as in SQL."""

    part: Node


type AggregateFunction = Literal["count", "sum", "avg", "min", "max"]


@dataclass(frozen=True, slots=True)
class Aggregate(Node):
    """``function(ref)``."""

    function: AggregateFunction
    ref: ColumnRef


@dataclass(frozen=True, slots=True)
class CountAll(Node):
    """``count(*)``: a node of its own, so no other function can lack its column."""


def conjunction(parts: Iterable[Node], /) -> Node:
    """The predicates combined with AND, in order: the part itself when there is one, so
    ``where(a)`` and a conjunction of ``a`` alone are one tree. A nested ``And`` is flattened at
    any depth."""
    flat = tuple(_flattened(parts))
    return flat[0] if len(flat) == 1 else And(flat)


def _flattened(parts: Iterable[Node]) -> Iterator[Node]:
    for part in parts:
        if type(part) is And:
            yield from _flattened(part.parts)
        else:
            yield part


def columns_read(condition: Node, /) -> list[ColumnRef]:
    """The columns a condition reads."""
    match condition:
        case And(parts) | Or(parts):
            return [ref for part in parts for ref in columns_read(part)]
        case Not(part):
            return columns_read(part)
        case Compare(_, left, right):
            return [left, right] if isinstance(right, ColumnRef) else [left]
        case IsNull(ref) | InValues(ref):
            return [ref]
        case _:
            raise TypeError(f"{type(condition).__qualname__} is not a condition")
