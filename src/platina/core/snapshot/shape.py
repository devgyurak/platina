"""``RowShape``: where a class keeps its key, parent key and version among its column values.

``model`` declares entities and ``changes`` writes their rows, and ``changes`` cannot import
``model`` (ADR-0012). The shape is the part of a declaration that writing a row needs; the entity
class holds it under :data:`SHAPE`, set once when the class is created.
"""

import types
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final

from platina.core.errors import SourceLocation
from platina.core.expr.refs import ColumnRef

SHAPE: Final = "__platina_shape__"


@dataclass(frozen=True, slots=True)
class RelationShape:
    """A relation: whether it is a collection, whether the class owns its rows, and the key column
    that decides its rows - its own for a single relation, the child's for a collection."""

    collection: bool
    owned: bool
    key: Callable[[], ColumnRef]
    """Resolved on use: the declaration names the other class through a lambda."""


@dataclass(frozen=True, slots=True)
class InvariantShape:
    """An ``@invariant`` method: its name, the columns that ``fields=`` names, and where it is."""

    name: str
    fields: Callable[[], tuple[ColumnRef, ...]]
    """Resolved on use: a user's lambda."""
    location: SourceLocation | None


@dataclass(frozen=True, slots=True)
class RowShape:
    """The columns of an entity class by position."""

    names: tuple[str, ...]
    """The column names in declaration order, the order of a row's values."""
    key: int
    parent: int | None = None
    """The ``parent_fk`` column of an owned child."""
    identity: bool = False
    """Whether the database makes the key, so that a new row has none."""
    parent_class: Callable[[], object] | None = None
    """The root an owned child belongs to, as the ``parent_fk`` names it (a user's lambda)."""
    relations: Mapping[str, RelationShape] = field(default=types.MappingProxyType({}))
    invariants: tuple[InvariantShape, ...] = ()

    @property
    def key_name(self) -> str:
        return self.names[self.key]


def shape_of(cls: type[object], /) -> RowShape:
    """The shape of an entity class; a ``TypeError`` for any other class (a core bug)."""
    shape = cls.__dict__.get(SHAPE)
    if not isinstance(shape, RowShape):
        raise TypeError(f"{cls.__qualname__} has no row shape: it is not an entity class")
    return shape
