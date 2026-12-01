"""``Ordering[O]``: a column of ``O`` in descending order (``Order.created_at.desc()``).

Built by ``Column.desc()`` (#9 part E3, maintainer 2026-12-01); an ``Index`` takes it beside plain
columns, and a query's ``order_by`` may take the same type later (#52). It has the shape of
``Pred``: frozen, equal and hashed by its fields, no public constructor, covariant in its owner
(declared, as ``Column`` and ``Pred`` are). It is not an operand (``Expr``) and has no ``.desc()``
or ``.asc()`` of its own; it names its column by ``ColumnRef`` (ADR-0012 point 4). Not exported
from ``platina``, like ``Pred``.
"""

from dataclasses import dataclass
from typing import Any, Generic, Never, TypeVar

from platina.core.expr.refs import ColumnRef

_O_co = TypeVar("_O_co", covariant=True)


@dataclass(frozen=True, slots=True, init=False)
class Ordering(Generic[_O_co]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """A column of ``O`` and its direction; only the core builds one, through
    :func:`build_ordering`."""

    ref: ColumnRef
    descending: bool

    def __init__(self, never: Never, /) -> None:
        """Typed with ``Never`` so that ``Ordering(...)`` is a type error, like ``Pred(...)``."""
        raise TypeError("Ordering has no public constructor; call .desc() on a column")


def build_ordering(ref: ColumnRef, descending: bool, /) -> Ordering[Any]:
    """The core's constructor of an ordering."""
    ordering_class: type[Ordering[Any]] = Ordering
    ordering = object.__new__(ordering_class)
    object.__setattr__(ordering, "ref", ref)
    object.__setattr__(ordering, "descending", descending)
    return ordering
