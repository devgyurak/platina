"""The change types the declarations name (design 4.3-4.4, ADR-0010), declared before they work.

``Entity.set`` / ``delete`` / ``where`` have their final signatures now (#9), so the types they
name exist; nothing builds one yet. #13 gives ``Op`` / ``RelOp`` / ``Changes`` their construction
and meaning (``.to()``, ``+``, the final diff) and #83 ``RowSet``'s. Variance is declared, not
inferred (spike 0009), and pinned by type tests: ``Op`` covariant in its owner (ADR-0004 Decision
3), ``RelOp`` and ``RowSet`` invariant.
"""

from typing import Generic, TypeVar

_O_co = TypeVar("_O_co", covariant=True)
_O = TypeVar("_O")
_E = TypeVar("_E")


class Op(Generic[_O_co]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """A field operation on a row of ``O`` (``Order.status.to(PAID)``); built from #13 on."""

    __slots__ = ()


class RelOp(Generic[_O]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """An operation on the owned children of a row of ``O`` (``Order.items.add(item)``).

    Invariant: with a covariant owner both checkers accepted another entity's operation in
    ``insert`` (spike 0007 F11). Not an ``Op``, so a set change rejects it by type.
    """

    __slots__ = ()


class RowSet(Generic[_E]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """The rows of ``E`` that match (``Order.where(...)``, ADR-0011); built from #83 on."""

    __slots__ = ()


class Changes:
    """What a use case returns: the changes of one step, as data (design 4.4); built from #13 on."""

    __slots__ = ()
