"""``Entity``: the base class of every entity (design 4.2, ADR-0003).

``class Order(Entity, table="orders", aggregate_root=True)`` declares an entity;
``Order(number="A-1", ...)`` builds a new one with the keyword constructor. The base class, not a
decorator or a metaclass, carries ``dataclass_transform`` and the table keywords: any metaclass
makes mypy (and with a ``__new__`` taking ``**kwargs``, pyright too) stop checking those keywords
(spike 0010). So no class is generated per entity: ``Entity`` has one slot,
``__platina_state__``, holding a frozen state from ``core/snapshot`` (design 10.8), and the
members a type checker must not see (``__init__``, ``__eq__``, ``__setattr__``, ...) are set on
``Entity`` after its body (``instances``); a visible ``__setattr__`` would let both checkers accept
any attribute assignment (spike 0010 E). This module holds the class-creation rules.

What a new entity holds:
- a ``uuid7`` key comes from the active ID source (``core/snapshot/ids``); building any entity
  outside an invocation is a ``UsageError`` (ADR-0002 Decision 4), an ``identity``-key one too;
- an ``identity`` key, a server default, ``version`` and a ``parent_fk`` column have no value yet
  (:data:`UNSET`); reading one is a ``UsageError`` (#76);
- equality compares the entity type and every column value, a column without a value equal only
  to one without; the hash is the entity type and the key (ADR-0003 Decision 4);
- entities are identified by identity: ``copy``, ``deepcopy`` and ``pickle`` are ``UsageError``s;
- relations (``Rel`` / ``Owned``) stay out of equality, hash, ``repr`` and the constructor. A loaded
  row gives the relations that were loaded and raises ``RelationNotLoaded`` for the others; on a
  new entity reading one is a ``UsageError``.

``ref`` and ``stub`` build a ref and a loaded snapshot (``stubs``), ``set`` and ``delete`` a
``Changes``. ``where`` has its final signature, so a field with this name is a type error; until its
issue delivers it, it raises ``NotImplementedError`` naming the issue (design 10.8).
"""

import annotationlib
import types
from collections.abc import Callable
from typing import Any, Never, Self, cast, dataclass_transform
from uuid import UUID

from platina.core.changes.changes import Changes
from platina.core.changes.types import Op, RelOp, RowSet
from platina.core.changes.writes import delete_row, set_row
from platina.core.errors import UsageError
from platina.core.expr.pred import Pred
from platina.core.expr.refs import ColumnRef
from platina.core.model import declare
from platina.core.model.constraints import checked_invariants, checked_meta, unprotected
from platina.core.model.fields import Col, FieldSpec, column_ref, is_column
from platina.core.model.instances import column_reader, install_members, relation_reader
from platina.core.model.kinds import FieldKind
from platina.core.model.layout import LAYOUT, Layout
from platina.core.model.locations import location_of
from platina.core.model.relations import Owned, Rel, RelationSpec, is_relation_field
from platina.core.model.specifiers import (
    column,
    embedded,
    fk,
    many_to_one,
    one_to_many,
    owns_many,
    parent_fk,
    pk,
    version_column,
)
from platina.core.model.stubs import build_ref, build_stub
from platina.core.snapshot.shape import SHAPE, InvariantShape, RelationShape, RowShape
from platina.core.snapshot.storage import STATE

RESERVED = ("ref", "where", "stub", "set", "delete")
PENDING = types.MappingProxyType({"where": "#83"})

_GENERATED = (
    "__init__",
    "__eq__",
    "__hash__",
    "__setattr__",
    "__delattr__",
    "__slots__",
    "__init_subclass__",  # a class that skips Entity's would let subclasses and checks through
    "__copy__",
    "__deepcopy__",
    "__reduce__",
    "__reduce_ex__",
    "__replace__",
)

_KINDS: tuple[FieldKind, ...] = ("column", "pk", "fk", "parent_fk", "embedded", "version")
_INTERNAL = (LAYOUT, STATE, "__signature__")


@dataclass_transform(
    kw_only_default=True,
    frozen_default=True,
    field_specifiers=(
        column,
        pk,
        fk,
        parent_fk,
        embedded,
        version_column,
        many_to_one,
        one_to_many,
        owns_many,
    ),
)
class Entity:
    """The base of every entity: ``class Order(Entity, table="orders")``."""

    __slots__ = (STATE,)

    def __init__(self, never: Never, /) -> None:
        """Seen by the type checkers only, so that ``Entity()`` is a type error; each entity's
        constructor is synthesised from its fields, and the one that runs is set below."""
        raise NotImplementedError

    def __init_subclass__(cls, *, table: str, aggregate_root: bool = False) -> None:
        super().__init_subclass__()
        _declare(cls, table, aggregate_root)

    @classmethod
    def ref(cls, id: UUID, /, *, expected_version: int | None = None) -> Self:
        """A request to load the row with key ``id``: pass it to ``bind``, and the use case gets
        the loaded row. Reading it is ``UnloadedReference``. ``expected_version``, the version an
        earlier request read, makes the run fail with ``VersionMismatch`` when the row has another
        one (design 4.6)."""
        return build_ref(cls, id, expected_version)

    @classmethod
    def where(cls, pred: Pred[Self], /, *preds: Pred[Self]) -> RowSet[Self]:
        """The rows of this entity that match every predicate (ADR-0011, #83)."""
        raise _pending(cls, "where")

    @classmethod
    def stub(cls, **fields: object) -> Self:
        """A loaded snapshot for a test, from columns and relations by name (design 4.12). Only
        IDs and declared defaults are filled in; reading a column that was not given is a
        ``UsageError``."""
        return build_stub(cls, fields)

    def set(self, *ops: Op[Self] | RelOp[Self]) -> Changes:
        """The changes that apply ``ops`` to this loaded row; this object does not change. Without
        operations nothing is written (design 4.4)."""
        return set_row(self, ops)

    def delete(self) -> Changes:
        """The change that deletes this loaded row and, for an aggregate root, every row of its
        owned relations, loaded or not (ADR-0010)."""
        return delete_row(self)


def _pending(cls: type[object], name: str) -> NotImplementedError:
    return NotImplementedError(
        f"{cls.__qualname__}.{name} is not implemented yet; it arrives with {PENDING[name]}"
    )


# --------------------------------------------------------------------------- class creation


def _declare(cls: type[Entity], table: object, aggregate_root: object) -> None:
    """The class-creation rules of an entity, in order, then its layout and claims."""
    _reject_bases(cls)
    checked_table = _checked_table(cls, table)
    checked_root = _checked_aggregate_root(cls, aggregate_root)
    _reject_reserved(cls)
    declare.reject_generated(cls, _GENERATED, "Entity")
    declare.reject_generated(cls, _INTERNAL, "Entity")
    declare.reject_post_init(cls, "Entity")
    declared = declare.annotated_fields(cls, kind="entity")
    relation_names = declare.relation_names(cls, declared)
    checked = _checked_members(cls, declared, relation_names)
    names = tuple(name for name in declared if name not in relation_names)
    relations = tuple(item for item in checked if is_relation_field(item))
    cols = tuple(item for item in checked if not is_relation_field(item))
    specs = tuple(col.spec() for col in cols)
    key = _key_index(cls, names, specs)
    _reject_second_version(cls, names, specs)
    _reject_key_generation(cls, names[key], specs[key])
    specified = {name: vars(cls)[name].spec() for name in relation_names}
    layout = _layout(cls, checked_table, checked_root, names, specs, key, specified)
    _claim(cls, cols, relations, layout)


def _reject_bases(cls: type[object]) -> None:
    if cls.__bases__ != (Entity,):
        bases = ", ".join(base.__qualname__ for base in cls.__bases__)
        raise UsageError(
            f"{cls.__qualname__} derives from {bases}: an entity derives from Entity only",
            entity=cls,
            hint="declare each entity directly on Entity; share code through functions, not "
            "base classes",
        )


def _checked_table(cls: type[object], table: object) -> str:
    if not isinstance(table, str) or not table:
        raise UsageError(
            f"{cls.__qualname__}'s table= must be a non-empty string, got {table!r}",
            entity=cls,
            hint=f'class {cls.__qualname__}(Entity, table="...")',
        )
    return table


def _checked_aggregate_root(cls: type[object], aggregate_root: object) -> bool:
    if not isinstance(aggregate_root, bool):
        raise UsageError(
            f"{cls.__qualname__}'s aggregate_root= must be True or False, got {aggregate_root!r}",
            entity=cls,
            hint="aggregate_root=True declares the root of an aggregate (ADR-0010)",
        )
    return aggregate_root


def _checked_members(
    cls: type[object], declared: tuple[str, ...], relation_names: tuple[str, ...]
) -> list[Col[Any] | Rel[Any] | Owned[Any]]:
    """Each field and relation, checked in one pass in declaration order, so the first mistake
    is reported whatever its kind."""
    return [
        declare.relation(cls, name)
        if name in relation_names
        else declare.field(cls, name, kinds=_KINDS, kind="entity", server_default=True)
        for name in declared
    ]


def _key_index(cls: type[object], names: tuple[str, ...], specs: tuple[FieldSpec, ...]) -> int:
    """The position of the one ``pk()`` field."""
    keys = [index for index, spec in enumerate(specs) if spec.kind == "pk"]
    if len(keys) != 1:
        found = ", ".join(names[index] for index in keys) or "none"
        raise UsageError(
            f"{cls.__qualname__} needs exactly one pk() field (found: {found})",
            entity=cls,
            hint='declare the key once: `id: Col[Id[Order]] = pk()` (or pk(generated="identity"))',
        )
    return keys[0]


def _reject_second_version(
    cls: type[object], names: tuple[str, ...], specs: tuple[FieldSpec, ...]
) -> None:
    """At most one ``version_column()`` field (maintainer, 2026-12-01)."""
    versions = [names[index] for index, spec in enumerate(specs) if spec.kind == "version"]
    if len(versions) > 1:
        raise UsageError(
            f"{cls.__qualname__} has more than one version_column() field ({', '.join(versions)})",
            entity=cls,
            field=versions[1],
            hint="keep one version: `version: Col[int] = version_column()`",
        )


def _reject_key_generation(cls: type[object], name: str, spec: FieldSpec) -> None:
    if spec.generated not in ("uuid7", "identity", "projection"):
        raise UsageError(
            f"{cls.__qualname__}.{name} has pk(generated={spec.generated!r})",
            entity=cls,
            field=name,
            hint='generated= is "uuid7" (client-side, the default), "identity" (the database) or '
            '"projection" (a read model)',
        )


def _layout(
    cls: type[object],
    table: str,
    aggregate_root: bool,
    names: tuple[str, ...],
    specs: tuple[FieldSpec, ...],
    key: int,
    relations: dict[str, RelationSpec],
) -> Layout:
    """The layout, with the ``Meta`` and the ``@invariant`` methods read for shape."""
    parameters = tuple(name for name, spec in zip(names, specs, strict=True) if _is_parameter(spec))
    indexes, checks = checked_meta(cls)
    return Layout(
        table=table,
        aggregate_root=aggregate_root,
        names=names,
        specs=specs,
        key=key,
        signature=declare.keyword_signature(cls, parameters),
        parameters=frozenset(parameters),
        indexes=indexes,
        checks=checks,
        invariants=checked_invariants(cls),
        relations=types.MappingProxyType(relations),
    )


def _claim(
    cls: type[object],
    cols: tuple[Col[Any], ...],
    relations: tuple[Rel[Any] | Owned[Any], ...],
    layout: Layout,
) -> None:
    """Install the readers and the layout: the entity now owns its fields and relations."""
    for index, col in enumerate(cols):
        col.claim(column_reader(cls, index, layout))
    for relation in relations:
        relation.claim(relation_reader(cls))
    setattr(cls, LAYOUT, layout)
    setattr(cls, SHAPE, _shape(cls, layout))
    setattr(cls, "__signature__", layout.signature)  # noqa: B010 - a dunder the class body must not define


def _shape(cls: type[object], layout: Layout) -> RowShape:
    """What writing a row needs from the layout (``changes`` cannot read a declaration)."""
    kinds = [spec.kind for spec in layout.specs]
    parent = kinds.index("parent_fk") if "parent_fk" in kinds else None
    return RowShape(
        names=layout.names,
        key=layout.key,
        identity=layout.specs[layout.key].generated == "identity",
        parent=parent,
        parent_class=None if parent is None else layout.specs[parent].target,
        relations=types.MappingProxyType(
            {name: _relation_shape(spec) for name, spec in layout.relations.items()}
        ),
        invariants=tuple(
            _invariant_shape(cls, layout, name, fields) for name, fields in layout.invariants
        ),
    )


def _invariant_shape(
    cls: type[object], layout: Layout, name: str, fields: Callable[[], object]
) -> InvariantShape:
    specs = dict(zip(layout.names, layout.specs, strict=True))
    location = location_of(vars(cls)[name])

    def protected() -> tuple[ColumnRef, ...]:
        named = fields()
        columns = cast(tuple[object, ...], named) if isinstance(named, tuple) else ()
        refs = tuple(column_ref(column) for column in columns if is_column(column))
        if (  # seal says what is wrong with each (#9); a test may run without seal
            not refs
            or len(refs) != len(columns)
            or any(ref.owner is not cls or unprotected(specs[ref.name]) for ref in refs)
        ):
            raise UsageError(
                f"{cls.__qualname__}.{name}: @invariant(fields=...) is not a tuple of columns of "
                f"{cls.__qualname__} that a write can change",
                entity=cls,
                field=name,
                location=location,
                hint="name them by class access: `fields=lambda: (Order.status,)`. No key, version "
                "or server default: a rule over one is a `Check(...)`",
            )
        return refs

    return InvariantShape(name, protected, location)


def _relation_shape(spec: RelationSpec) -> RelationShape:
    def key() -> ColumnRef:
        column = spec.target()
        if not is_column(column):
            raise TypeError("a relation's key is not a column")  # seal reports it (#9)
        return column_ref(column)

    return RelationShape(spec.kind != "many_to_one", spec.kind == "owns_many", key)


def _reject_reserved(cls: type[object]) -> None:
    annotations = annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)
    declared = set(cls.__dict__) | set(annotations)
    taken = [name for name in RESERVED if name in declared]
    if taken:
        raise UsageError(
            f"{cls.__qualname__}.{taken[0]} uses a name Entity reserves ({', '.join(RESERVED)})",
            entity=cls,
            field=taken[0],
            hint=f"rename the field or method (for example `{taken[0]}_at` or `{taken[0]}_kind`)",
        )


def _is_parameter(spec: FieldSpec) -> bool:
    """Whether the constructor takes the field: not a key, a version, a server default or the
    parent key of an owned child (ADR-0003 Decision 2, #49)."""
    return spec.kind in ("column", "fk", "embedded") and spec.server_default is None


install_members(Entity)
