"""The expression AST: ``Node`` and the nodes built so far (design 10.6).

``Node`` is the base of AST nodes; the AST of #10 grows below it. It is not the public operand
marker ``Expr`` (``operand``): a node's fields hold nodes or ``ColumnRef``s, never a ``Column``
(ADR-0012 point 4). ``server_now()`` builds a node and reads no clock: the database evaluates it
(``DEFAULT now()``).
"""

from dataclasses import dataclass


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
