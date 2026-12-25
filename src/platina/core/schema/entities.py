"""The sealed entity map: what seal resolved about the entities and events of an app.

Seal's pure checks (``platina.core.model.seal``) build it from a ``Registry`` (ADR-0014), and the
packages below the declarations read it as an argument - the planner, ``sql``, the driver's
adapters, ``migrate`` (ADR-0012 point 3; ADR-0014 point 7). It holds frozen metadata and the
classes as plain ``type`` objects, never a declaration object or the registry. An embedded value
is expanded into one column per field of its value class, named with the field's ``prefix``.
"""

from dataclasses import dataclass
from typing import Literal

from platina.core.expr.nodes import Node
from platina.core.schema.mapping import ColumnType
from platina.core.schema.types import Generated

type _Class = type[object]
"""A class held by the map (``ColumnInfo`` has a field named ``type``)."""

type ColumnRole = Literal["column", "pk", "fk", "parent_fk", "version"]
"""What a column is to its entity; an embedded value's parts are plain columns."""

type RelationKind = Literal["many_to_one", "one_to_many", "owns_many"]
"""The specifier a relation was declared with."""


@dataclass(frozen=True, slots=True)
class ColumnInfo:
    """One column of an entity's table."""

    name: str
    """The SQL column name: the field name, or the embedded field's prefix and the part's name."""
    path: tuple[str, ...]
    """The field path on the entity: ``("status",)``, ``("total", "amount")`` for a part."""
    type: ColumnType
    nullable: bool
    role: ColumnRole
    references: _Class | None = None
    """The entity an ``fk`` / ``parent_fk`` points to."""
    generated: Generated | None = None
    """How the primary key of a new row is filled."""
    unique: bool = False
    """Declared ``unique=True``: at most one row has a value, so a Finder can use it."""
    embedded: _Class | None = None
    """The ``@value`` class this column is a part of."""
    server_default: Node | None = None
    """What the database fills in for a new row that has no value."""
    trigger: bool = False
    """A version that a trigger bumps when a writer outside Platina does not."""


@dataclass(frozen=True, slots=True)
class RelationInfo:
    """A relation of an entity, resolved."""

    name: str
    kind: RelationKind
    target: type[object]
    """The related entity: the one row of ``many_to_one``, the child of a collection."""
    key: tuple[str, ...]
    """The key column's field path: on the declaring entity for ``many_to_one``, on the child
    otherwise."""
    nullable: bool = False
    """``Rel[E | None]``: a ``many_to_one`` over a nullable key."""
    order_by: tuple[str, ...] | None = None
    """The child's field path a collection is ordered by."""


@dataclass(frozen=True, slots=True)
class IndexTerm:
    """A column of an index: its field path and whether it is in descending order."""

    path: tuple[str, ...]
    descending: bool


@dataclass(frozen=True, slots=True)
class IndexInfo:
    """An index of ``Meta.indexes``; its name follows from its terms (ADR-0017); ``unique=`` and
    a partial form are #70's."""

    terms: tuple[IndexTerm, ...]


@dataclass(frozen=True, slots=True)
class CheckInfo:
    """A check of ``Meta.checks``: the predicate's AST node, over the entity's columns."""

    node: Node


@dataclass(frozen=True, slots=True)
class InvariantInfo:
    """An ``@invariant`` method and the field paths it protects (seal stage ④, #83 / #33, reads
    them; #91 runs the method)."""

    name: str
    fields: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class EntityInfo:
    """An entity and its table."""

    cls: type[object]
    table: str
    aggregate_root: bool
    key: str
    """The primary key's column name."""
    columns: tuple[ColumnInfo, ...]
    relations: tuple[RelationInfo, ...]
    root: type[object] | None = None
    """The aggregate root of an owned child (through its ``parent_fk``)."""
    indexes: tuple[IndexInfo, ...] = ()
    checks: tuple[CheckInfo, ...] = ()
    invariants: tuple[InvariantInfo, ...] = ()

    @property
    def identity(self) -> str | None:
        """The key's column when the database makes the key; its insert returns it."""
        return self.key if self.column(self.key).generated == "identity" else None

    @property
    def version(self) -> str | None:
        """The ``version_column()``, if the entity has one."""
        return next((column.name for column in self.columns if column.role == "version"), None)

    def column(self, *path: str) -> ColumnInfo:
        """The column at the field path ``path``; a ``KeyError`` when there is none."""
        for info in self.columns:
            if info.path == path:
                return info
        raise KeyError(".".join(path))

    def relation(self, name: str, /) -> RelationInfo:
        """The relation ``name``; a ``KeyError`` when there is none."""
        for info in self.relations:
            if info.name == name:
                return info
        raise KeyError(name)


@dataclass(frozen=True, slots=True)
class EventField:
    """A field of an event, or of a ``@value`` in one."""

    name: str
    cls: _Class
    """The class of its values."""
    type: ColumnType | None
    """``None`` for a ``@value``, which has ``parts`` instead."""
    nullable: bool = False
    parts: tuple[EventField, ...] = ()


@dataclass(frozen=True, slots=True)
class EventInfo:
    """An event and the aggregate it belongs to."""

    cls: type[object]
    name: str
    """What the event log calls it: the module and the class (``shop.billing.OrderPaid``)."""
    aggregate: type[object]
    """The aggregate root entity."""
    aggregate_field: str
    """The event's field that holds the root's key."""
    fields: tuple[EventField, ...]
    ordered: bool = True
    """Whether the version of the aggregate root orders it among the root's events."""


@dataclass(frozen=True, slots=True)
class EntityMap:
    """The entities and events of an app, in registry order."""

    entities: tuple[EntityInfo, ...]
    events: tuple[EventInfo, ...] = ()

    def entity(self, cls: type[object], /) -> EntityInfo:
        """The entity ``cls``; a ``KeyError`` when it is not part of the map."""
        for info in self.entities:
            if info.cls is cls:
                return info
        raise KeyError(cls.__qualname__)

    def event(self, cls: type[object], /) -> EventInfo:
        """The event ``cls``; a ``KeyError`` when it is not part of the map."""
        for info in self.events:
            if info.cls is cls:
                return info
        raise KeyError(cls.__qualname__)
