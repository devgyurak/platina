"""Snapshot storage: the frozen state an entity instance holds (design 10.8, ADR-0012).

An entity keeps one slot, :data:`STATE`, holding one of these states:

- :class:`NewRow`: built by its constructor, not committed;
- :class:`LoadedRow`: a row as loaded, or as ``Entity.stub`` builds it, with the relations that
  were loaded with it;
- :class:`RefRow`: a request to load a row (``Order.ref(id)``, a Finder's result), no values;
- :class:`ViewRow`: what ``chain`` hands out (#13), the latest :class:`LoadedRow` of a cell.

Column values are a tuple in the entity's declaration order. A column without a value yet (an
``identity`` key before commit, a server default, ``version``, the parent key of a constructed
owned child, a column a stub was not given) holds :data:`UNSET`, which is distinct from ``None``.

What a state means for a read - the value, or which error - is the entity's business
(``platina.core.model.entity``); storage only keeps and hands out.
"""

import enum
import types
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from platina.core.errors import SourceLocation
from platina.core.expr.refs import ColumnRef

STATE: Final = "__platina_state__"
"""The one slot of an entity."""


class Unset(enum.Enum):
    """The marker of a column that has no value yet."""

    UNSET = enum.auto()

    def __repr__(self) -> str:
        return "<unset>"


UNSET = Unset.UNSET


class Outdated(enum.Enum):
    """Stands for a loaded relation that an earlier step of a ``chain`` may have changed without
    the chain knowing how: which rows match a key is the database's to say."""

    OUTDATED = enum.auto()


OUTDATED = Outdated.OUTDATED


@dataclass(frozen=True, slots=True, repr=False)
class Hidden:
    """Stands for a value an ``@invariant`` may not read: its ``fields=`` does not name it, so a
    write to it would not check the invariant again (ADR-0016). It says which invariant it was
    hidden from, for the error of a read."""

    invariant: str
    step: str
    usecase: str | None
    location: SourceLocation | None

    def __repr__(self) -> str:
        return f"<hidden from {self.invariant}>"


NO_RELATIONS: Final[Mapping[str, object]] = types.MappingProxyType({})


@dataclass(frozen=True, slots=True)
class NewRow:
    """A new entity, built by its constructor and not yet committed."""

    values: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class LoadedRow:
    """A row as loaded, or as a stub builds it (ADR-0010: stubs are loaded snapshots).

    ``relations`` holds the loaded relations by name - a tuple of entities for a collection, an
    entity or ``None`` for a single one, or :data:`OUTDATED` - and nothing for a relation that was
    not loaded.
    """

    values: tuple[object, ...]
    relations: Mapping[str, object] = field(default=NO_RELATIONS, hash=False)
    stub: frozenset[str] | None = field(default=None, compare=False, repr=False)
    """For a stub, the columns it filled in itself because the test did not give them; ``None`` for
    any other row."""
    token: object = field(default=None, compare=False, repr=False)
    """What tells a row without a key apart (a new child with an ``identity`` key inside a chain,
    a stub whose key was not given): the same object in every state of the row."""

    def __post_init__(self) -> None:
        if self.relations is NO_RELATIONS:
            return
        # A copy behind a proxy: the caller keeps no way to change a snapshot.
        frozen = types.MappingProxyType(dict(self.relations))
        object.__setattr__(self, "relations", frozen)


@dataclass(frozen=True, slots=True)
class RefRow:
    """A request to load the row whose ``column`` equals ``value`` (the key, or a Finder's
    column); ``expected_version`` is compared with the loaded ``version`` (design 4.6)."""

    column: ColumnRef
    value: object
    expected_version: int | None = None


class Cell:
    """The latest state of one row inside a ``chain`` block (#13), the only mutable object of
    this package: one chain owns it, inside one synchronous call, and ``row`` is always a whole
    frozen state. ``closed`` is set when the block ends: from then on the view is only read."""

    __slots__ = ("closed", "row")

    def __init__(self, row: LoadedRow, /) -> None:
        self.row = row
        self.closed = False


@dataclass(frozen=True, slots=True, eq=False)
class ViewRow:
    """The state of a chain view: it reads the current row of its cell."""

    cell: Cell


type RowState = NewRow | LoadedRow | RefRow | ViewRow


def read(state: NewRow | LoadedRow, index: int, /) -> object:
    """The stored value at ``index``, :data:`UNSET` included; the caller decides what that means."""
    return state.values[index]


def instance_of[E](cls: type[E], state: RowState, /) -> E:
    """An entity of ``cls`` in ``state``, without its constructor: refs, loaded rows and views
    are built this way, by the core only."""
    instance: E = object.__new__(cls)
    object.__setattr__(instance, STATE, state)
    return instance


def state_of(instance: Any, /) -> RowState:
    """The raw state of an entity, whatever it is: no error for a ref or a moved snapshot."""
    state: RowState = object.__getattribute__(instance, STATE)
    return state
