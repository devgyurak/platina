"""Spike 0008: V-A + V-D6 written as an inline-typed `.py` class with overload implementations
(the library is not a stub). Only the shape matters; bodies raise as the design says."""

from typing import Generic, TypeVar, overload, reveal_type

_O_co = TypeVar("_O_co", covariant=True)
_T = TypeVar("_T")


class UsageError(Exception):
    pass


class Pred(Generic[_O_co]):  # noqa: UP046 - variance is declared, as ADR-0004 Decision 3 requires
    def __bool__(self) -> bool:
        raise UsageError("a predicate has no truth value")


class NullComparison:
    """Never built: the operator raises first. It only types `col == None`."""


class Column(Generic[_O_co, _T]):  # noqa: UP046 - see Pred
    def __init__(self, owner: type[_O_co], name: str) -> None:
        self.owner = owner
        self.name = name

    def is_null[U](self: Column[_O_co, U | None], /) -> Pred[_O_co]:
        return Pred()

    @overload  # type: ignore[override]  # spike 0001 L2: __eq__ does not return bool
    def __eq__(self, other: None, /) -> NullComparison: ...
    @overload
    def __eq__[O2](self, other: Column[O2, _T], /) -> Pred[_O_co | O2]: ...
    @overload
    def __eq__[O2](self, other: Column[O2, _T | None], /) -> Pred[_O_co | O2]: ...
    @overload
    def __eq__[O2, U](
        self: Column[_O_co, U | None], other: Column[O2, U], /
    ) -> Pred[_O_co | O2]: ...
    @overload
    def __eq__(self, other: _T, /) -> Pred[_O_co]: ...
    def __eq__(self, other: object, /) -> Pred[object] | NullComparison:  # pyright: ignore[reportIncompatibleMethodOverride]
        if other is None:
            raise UsageError("compare with None through is_null() / is_not_null()")
        return Pred()

    # V-D6: no `None` overload on the ordering operators (the reproduction's item 1)
    @overload
    def __ge__[O2](self, other: Column[O2, _T | None], /) -> Pred[_O_co | O2]: ...
    @overload
    def __ge__[O2, U](
        self: Column[_O_co, U | None], other: Column[O2, U], /
    ) -> Pred[_O_co | O2]: ...
    @overload
    def __ge__[O2](self, other: Column[O2, _T], /) -> Pred[_O_co | O2]: ...
    @overload
    def __ge__(self, other: _T, /) -> Pred[_O_co]: ...
    def __ge__(self, other: object, /) -> Pred[object]:
        if other is None:
            raise UsageError("ordering against None is never true in SQL")
        return Pred()

    __hash__ = None  # type: ignore[assignment]


class Order:
    pass


def probe(nullable: Column[Order, int | None], plain: Column[Order, int]) -> None:
    reveal_type(nullable.is_null())
    reveal_type(nullable == None)  # noqa: E711
    reveal_type(plain == None)  # noqa: E711
    reveal_type(nullable >= None)
    reveal_type(plain >= 1)
    reveal_type(nullable == plain)
    reveal_type(plain == nullable)
    reveal_type(plain >= None)  # the expected operator error (non-null)
