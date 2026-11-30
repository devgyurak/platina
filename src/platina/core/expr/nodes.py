"""Expression values that declarations take as operands (design section 4.2).

``Expr`` is the operand marker; the expression AST of #10 grows below it. ``server_now()`` builds a
node and reads no clock: the database evaluates it (``DEFAULT now()``).
"""

from dataclasses import dataclass


class Expr:
    """An expression a declaration takes as an operand (``column(server_default=...)``)."""

    __slots__ = ()


@dataclass(frozen=True)
class ServerNow(Expr):
    """The database's current time as a column's server default."""

    # Slotted by hand rather than ``slots=True``: on CPython 3.14.4 setting an undeclared
    # attribute on a ``slots=True`` frozen dataclass raised ``TypeError`` instead of
    # ``FrozenInstanceError`` (observed on 3.14.4; 3.14.6 and later behave normally). The write
    # is rejected either way; which patch releases are supported is the maintainer's decision.
    __slots__ = ()


def server_now() -> Expr:
    """``column(server_default=server_now())``: the row gets the database's time on insert."""
    return ServerNow()
