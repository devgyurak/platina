"""``Pred[O]``: a predicate over columns of ``O`` (``Order.where(Order.status == PAID)``).

Built by the comparison operators of ``Column``, ``in_`` and the null tests (#9's comparisons
part); it holds an AST node, which names columns by ``ColumnRef`` (ADR-0012 point 4). Covariant in
its owner, declared (spike 0006 O1, spike 0009): ``Order.where(...)`` rejects a predicate over
``Order | Wallet`` because of it. A ``Pred`` is an operand (``Expr[O]``).

Equal and hashed by its node, so by the values it holds (like ``Op``); a predicate holding an
unhashable value has no hash. Values compare by Python equality (``== 1`` and ``== 1.0`` are one
predicate), so whatever keys on a ``Pred`` reads the parameters' values and types from the AST at
hand, not from the one it keyed on. It has no truth value: ``bool(pred)`` raises ``UsageError``, so
``if Order.status == s:``, ``pred1 and pred2`` and a chained comparison fail at once. ``__bool__``
is typed ``-> bool``, not ``-> Never``: with ``Never`` pyright rejects ``if p:`` but mypy, without
``warn_unreachable``, stays silent and stops checking the code after it (maintainer, 2026-12-01).
"""

from dataclasses import dataclass
from typing import Any, Never, TypeVar

from platina.core.errors import UsageError
from platina.core.expr.nodes import Node
from platina.core.expr.operand import Expr

_O_co = TypeVar("_O_co", covariant=True)


@dataclass(frozen=True, slots=True, init=False)
class Pred(Expr[_O_co]):
    """A predicate over columns of ``O``; only the core builds one, through :func:`build_pred`."""

    node: Node

    def __init__(self, never: Never, /) -> None:
        """Typed with ``Never`` so that ``Pred(...)`` is a type error, like ``Op(...)``."""
        raise TypeError("Pred has no public constructor; compare a column to build one")

    def __bool__(self) -> bool:
        raise UsageError(
            "a predicate has no truth value",
            hint="pass each predicate to where(...) (they are combined with AND); to branch on "
            "a value, compare the values of an instance (`order.status == PAID`)",
        )


def build_pred(node: Node, /) -> Pred[Any]:
    """The core's constructor of a predicate."""
    pred_class: type[Pred[Any]] = Pred
    pred = object.__new__(pred_class)
    object.__setattr__(pred, "node", node)
    return pred


class UseIsNull:
    """What ``col == None`` / ``col != None`` are typed as: not a predicate, so every place that
    requires one rejects it in both checkers (spike 0008 V-D6). Never built: the operator raises
    ``UsageError`` first. Not exported; named after the fix because checker messages show it."""

    __slots__ = ()

    def __init__(self, never: Never, /) -> None:
        raise TypeError("UseIsNull is a type only; compare with is_null() / is_not_null()")
