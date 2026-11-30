"""``Expr[O]``: the operand marker, not exported (design 8.2, spike 0011).

What a declaration or a query takes as an operand: a column (``Order.status``), a path column
(``Order.total.path(Money.amount)``) and a predicate (``Order.status == PAID``, #9's comparisons
part) are each an ``Expr`` of their owner. Covariant in the owner, declared (spike 0011): an
``Expr[Order]`` is an ``Expr[object]``, the type of a place that takes operands of any entity.
An ownerless operand is an ``Expr[object]``; nothing builds an ``Expr[Never]``, which would pass
every place that fixes the owner (maintainer, 2026-11-30).

AST nodes never name the marker: their fields hold a ``Node`` or a ``ColumnRef`` (ADR-0012 point
4). The marker has no members, so it adds no behaviour to the classes that derive from it.
"""

from typing import Generic, TypeIs, TypeVar

_O_co = TypeVar("_O_co", covariant=True)


class Expr(Generic[_O_co]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """An operand over columns of ``O``: a column, a path column or a predicate."""

    __slots__ = ()


def is_operand(value: object, /) -> TypeIs[Expr[object]]:
    """Whether ``value`` is an operand (a column, a path column or a predicate).

    Narrows to ``Expr[object]``: a bare ``isinstance`` narrows to ``Expr[Any]``, which mypy then
    accepts as an operand of any owner (spike 0011, reproduction).
    """
    return isinstance(value, Expr)
