"""What a relation holds when only a part of it was loaded (design 4.7).

``len(order.items)`` is the number of rows after ``Load(Order.items.count())``, and
``if order.items:`` whether there is one after ``.exists()``. Anything that needs a row raises
``RelationNotLoaded``: a part never passes for the whole.
"""

from collections.abc import Iterator, Sequence
from typing import Never, final, overload

from platina.core.errors import RelationNotLoaded
from platina.core.expr.refs import RelationRef
from platina.core.snapshot.frames import caller_location


class _NoRows(Sequence[object]):
    __slots__ = ("_loaded", "relation")

    def __init__(self, relation: RelationRef, loaded: str, /) -> None:
        self.relation = relation
        self._loaded = loaded

    @overload
    def __getitem__(self, index: int, /) -> object: ...
    @overload
    def __getitem__(self, index: slice, /) -> Sequence[object]: ...
    def __getitem__(self, index: int | slice, /) -> object:
        raise self._not_loaded("its rows")

    def __iter__(self) -> Iterator[object]:
        raise self._not_loaded("its rows")

    def __contains__(self, value: object, /) -> bool:
        raise self._not_loaded("its rows")

    def __reversed__(self) -> Iterator[object]:
        raise self._not_loaded("its rows")

    def index(self, value: object, start: int = 0, stop: int | None = None) -> int:
        raise self._not_loaded("its rows")

    def count(self, value: object) -> int:
        raise self._not_loaded("its rows")

    def _not_loaded(self, wanted: str) -> RelationNotLoaded:
        label = f"{self.relation.owner.__qualname__}.{self.relation.name}"
        path = f"{label}.count()" if wanted == "its length" else label
        return RelationNotLoaded(
            f"only {self._loaded} of {label} was loaded, not {wanted}",
            entity=self.relation.owner,
            field=self.relation.name,
            location=caller_location(2),
            hint=f"load `{path}` instead of `{label}.{self._method()}`",
        )

    def _method(self) -> str:
        raise NotImplementedError


@final
class CountedRows(_NoRows):
    """The number of rows."""

    __slots__ = ("_length",)

    def __init__(self, relation: RelationRef, length: int, /) -> None:
        super().__init__(relation, "the number of rows")
        self._length = length

    def __len__(self) -> int:
        return self._length

    def __repr__(self) -> str:
        return f"<{self._length} row(s), not loaded>"

    def _method(self) -> str:
        return "count()"


@final
class ExistingRows(_NoRows):
    """Whether there is a row."""

    __slots__ = ("found",)

    def __init__(self, relation: RelationRef, found: bool, /) -> None:
        super().__init__(relation, "the existence of a row")
        self.found = found

    def __bool__(self) -> bool:
        return self.found

    def __len__(self) -> Never:
        raise self._not_loaded("its length")

    def __repr__(self) -> str:
        return f"<{'some rows' if self.found else 'no row'}, not loaded>"

    def _method(self) -> str:
        return "exists()"


@final
class FilteredRows(tuple[object, ...]):
    """The rows of a relation that matched a partial load's predicate. A tuple for the reader; a
    ``chain`` cannot tell whether a row a step writes matches."""

    __slots__ = ()
