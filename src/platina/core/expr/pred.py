"""``Pred[O]``: a predicate over columns of ``O`` (``Order.where(Order.status == PAID)``).

Declared now so that ``Entity.where`` has its final signature (#9); the comparisons that build
one, and the AST under it, come with #9's comparisons part and #10. Covariant in its owner,
declared (spike 0006 O1, spike 0009): ``Order.where(...)`` rejects a predicate over
``Order | Wallet`` because of it.
"""

from typing import Generic, TypeVar

_O_co = TypeVar("_O_co", covariant=True)


class Pred(Generic[_O_co]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """A predicate over columns of ``O``; built from #9's comparisons part on."""

    __slots__ = ()
