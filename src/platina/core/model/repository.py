"""``Repository[E]`` and ``Finder``: how to find a row by a column (design 4.3).

``by_number = Finder(Order.number)`` on a ``Repository[Order]`` makes ``orders.by_number("A-1")``
a ref: a request to load the ``Order`` whose number is ``A-1``. It does no I/O and reads nothing
until a use case takes it. Seal checks that the column is unique (#14). A named load declaration,
``payable = Profile(Order.items)``, is a plain class attribute; queries join with #52.

The Finders of ``Repository[E]`` are built on columns of ``E``; reading one through a repository of
another entity is a type error in both checkers (ADR-0004), and creating such a class a
``UsageError``.
"""

import types
import typing
from typing import Any, Self, TypeIs, overload

from platina.core.errors import UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.checks import check_value
from platina.core.model.fields import Column, column_ref, is_column, is_embedded
from platina.core.model.layout import layout_of
from platina.core.model.messages import field_access, field_label, usage
from platina.core.schema.types import is_entity_class, is_value_class
from platina.core.snapshot.storage import RefRow, instance_of


class Repository[E]:
    """The base of repositories: ``class OrderRepo(Repository[Order])``. An instance holds
    nothing; it only gives its Finders their type."""

    __slots__ = ()

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        entity = repository_entity(cls)
        for name, member in vars(cls).items():
            if is_finder(member) and finder_ref(member).owner is not entity:
                ref = finder_ref(member)
                raise UsageError(
                    f"{cls.__qualname__}.{name} finds by {field_label(ref)}, but "
                    f"{cls.__qualname__} is a Repository[{entity.__qualname__}]",
                    entity=entity,
                    hint=f"build it on a column of {entity.__qualname__}, or move it to the "
                    f"repository of {ref.owner.__qualname__}",
                )


class BoundFinder[E, T]:
    """A Finder read from a repository: call it with the value to find."""

    __slots__ = ("_column",)

    def __init__(self, column: ColumnRef, /) -> None:
        self._column = column

    def __call__(self, value: T, /) -> E:
        """A ref to the row whose column equals ``value``."""
        ref = self._column
        operation = f"the Finder of {field_label(ref)}"
        if value is None:
            raise usage(
                ref,
                f"{operation} got None, which no row equals in SQL",
                "a Finder finds one row by a value",
            )
        check_value(ref, value, operation)
        entity: type[E] = typing.cast(type[E], ref.owner)
        return instance_of(entity, RefRow(ref, value))


class Finder[E, T]:
    """Finds one row by a column: ``by_number = Finder(Order.number)``."""

    __slots__ = ("__platina_ref__", "_bound")

    def __init__(self, column: Column[E, T], /) -> None:
        self.__platina_ref__: ColumnRef = _checked_column(column)
        self._bound: BoundFinder[E, T] = BoundFinder(self.__platina_ref__)

    @overload
    def __get__(self, instance: None, owner: type[object], /) -> Self: ...
    @overload
    def __get__(self, instance: Repository[E], owner: type[object], /) -> BoundFinder[E, T]: ...
    def __get__(
        self, instance: Repository[E] | None, owner: type[object], /
    ) -> Self | BoundFinder[E, T]:
        return self if instance is None else self._bound


def finder_ref(finder: Finder[Any, Any], /) -> ColumnRef:
    """The column ``finder`` finds by (seal reads it)."""
    return finder.__platina_ref__


def is_finder(value: object, /) -> TypeIs[Finder[Any, Any]]:
    return isinstance(value, Finder)


def _checked_column(column: object) -> ColumnRef:
    if not is_column(column):
        raise UsageError(
            f"a Finder takes a column, not {type(column).__qualname__}",
            hint="`by_number = Finder(Order.number)`",
        )
    ref = column_ref(column)
    if not is_entity_class(ref.owner):
        kind = "@value" if is_value_class(ref.owner) else "@event"
        raise usage(
            ref,
            f"a Finder finds a row of an entity, and {field_access(ref)} is a field of the {kind} "
            f"{ref.owner.__qualname__}",
            "build it on a column of an entity",
        )
    if is_embedded(ref):
        raise usage(
            ref,
            f"a Finder compares one column, and {field_label(ref)} is a whole embedded value",
            "find by a part through its path: `Finder(Order.total.path(Money.amount))`",
        )
    return ref


def repository_entity(cls: type[object], /) -> type[object]:
    """``E`` of ``class OrderRepo(Repository[Order])``."""
    bases = types.get_original_bases(cls)
    arguments = [typing.get_args(base) for base in bases if typing.get_origin(base) is Repository]
    if len(bases) == 1 and len(arguments) == 1:
        (entity,) = arguments[0]
        if isinstance(entity, type) and is_entity_class(entity):
            layout_of(entity)  # refuses Entity itself
            return entity
    raise UsageError(
        f"{cls.__qualname__} does not name the entity it is a repository of",
        hint=f"derive it from Repository directly, for one entity and with no other base: "
        f"`class {cls.__name__}(Repository[Order])`",
    )
