"""``Entity``: the base class of every entity (design 4.2, ADR-0003).

``class Order(Entity, table="orders", aggregate_root=True)`` declares an entity;
``Order(number="A-1", ...)`` builds a new one with the keyword constructor. The base class, not a
decorator or a metaclass, carries ``dataclass_transform`` and the table keywords: any metaclass
makes mypy (and with a ``__new__`` taking ``**kwargs``, pyright too) stop checking those keywords
(spike 0010). So no class is generated per entity: ``Entity`` has one slot,
``__platina_state__``, holding a frozen state from ``core/snapshot`` (design 10.8), and the
members a type checker must not see (``__init__``, ``__eq__``, ``__setattr__``, ...) are set on
``Entity`` after its body; a visible ``__setattr__`` would let both checkers accept any
attribute assignment (spike 0010 E).

What a new entity holds:
- a ``uuid7`` key comes from the active ID source (``core/snapshot/ids``); building any entity
  outside an invocation is a ``UsageError`` (ADR-0002 Decision 4), an ``identity``-key one too;
- an ``identity`` key, a server default, ``version`` and a ``parent_fk`` column have no value yet
  (:data:`UNSET`); reading one is a ``UsageError`` (#76);
- equality compares the entity type and every column value, a column without a value equal only
  to one without; the hash is the entity type and the key (ADR-0003 Decision 4);
- entities are identified by identity: ``copy``, ``deepcopy`` and ``pickle`` are ``UsageError``s;
- relations (``Rel`` / ``Owned``) stay out of the state, so out of equality, hash, ``repr`` and the
  constructor; reading one on an instance raises ``NotImplementedError`` naming #11.

``ref``, ``where``, ``stub``, ``set`` and ``delete`` have their final signatures, so a field with
one of these names is a type error; until their issues deliver them they raise
``NotImplementedError`` naming the issue (design 10.8).
"""

import annotationlib
import inspect
import types
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Never, Self, dataclass_transform
from uuid import UUID

from platina.core.changes.types import Changes, Op, RelOp, RowSet
from platina.core.errors import UsageError
from platina.core.expr.pred import Pred
from platina.core.model import declare
from platina.core.model.constraints import Check, Index, checked_invariants, checked_meta
from platina.core.model.fields import Col, FieldSpec, immutable_field
from platina.core.model.kinds import FieldKind
from platina.core.model.relations import Owned, Rel, is_relation_field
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
from platina.core.schema.types import ENTITY_MARKER
from platina.core.snapshot.ids import active_source
from platina.core.snapshot.storage import UNSET, NewRow, RowState, read

RESERVED = ("ref", "where", "stub", "set", "delete")
PENDING = types.MappingProxyType(
    {"ref": "#11", "where": "#83", "stub": "#11", "set": "#13", "delete": "#13"}
)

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
_LAYOUT = "__platina_layout__"
_STATE = "__platina_state__"
_INTERNAL = (_LAYOUT, _STATE, "__signature__")


@dataclass(frozen=True, slots=True)
class Layout:
    """How an entity class stores its columns: names in declaration order, the key's position,
    the constructor, and which columns start without a value."""

    table: str
    aggregate_root: bool
    names: tuple[str, ...]
    specs: tuple[FieldSpec, ...]
    key: int
    signature: inspect.Signature
    parameters: frozenset[str]
    indexes: tuple[Index, ...]
    checks: tuple[Check, ...]
    invariants: tuple[tuple[str, Callable[[], object]], ...]
    """The ``@invariant`` methods' names and ``fields`` lambdas, in class-body order."""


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

    __slots__ = (_STATE,)

    def __init__(self, never: Never, /) -> None:
        """Seen by the type checkers only, so that ``Entity()`` is a type error; each entity's
        constructor is synthesised from its fields, and the one that runs is set below."""
        raise NotImplementedError

    def __init_subclass__(cls, *, table: str, aggregate_root: bool = False) -> None:
        super().__init_subclass__()
        _declare(cls, table, aggregate_root)

    @classmethod
    def ref(cls, id: UUID, /, *, expected_version: int | None = None) -> Self:
        """A reference to the row with key ``id``, loaded when the use case runs (#11)."""
        raise _pending(cls, "ref")

    @classmethod
    def where(cls, pred: Pred[Self], /, *preds: Pred[Self]) -> RowSet[Self]:
        """The rows of this entity that match every predicate (ADR-0011, #83)."""
        raise _pending(cls, "where")

    @classmethod
    def stub(cls, **fields: object) -> Self:
        """A loaded snapshot built in a test (#11)."""
        raise _pending(cls, "stub")

    def set(self, *ops: Op[Self] | RelOp[Self]) -> Changes:
        """The changes that apply ``ops`` to this row (#13)."""
        raise _pending(type(self), "set")

    def delete(self) -> Changes:
        """The change that deletes this row and its owned children (ADR-0010, #13)."""
        raise _pending(type(self), "delete")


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
    layout = _layout(cls, checked_table, checked_root, names, specs, key)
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
    if spec.generated not in ("uuid7", "identity"):
        raise UsageError(
            f"{cls.__qualname__}.{name} has pk(generated={spec.generated!r})",
            entity=cls,
            field=name,
            hint='generated= is "uuid7" (client-side, the default) or "identity" (the database)',
        )


def _layout(
    cls: type[object],
    table: str,
    aggregate_root: bool,
    names: tuple[str, ...],
    specs: tuple[FieldSpec, ...],
    key: int,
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
    )


def _claim(
    cls: type[object],
    cols: tuple[Col[Any], ...],
    relations: tuple[Rel[Any] | Owned[Any], ...],
    layout: Layout,
) -> None:
    """Install the readers and the layout: the entity now owns its fields and relations."""
    for index, col in enumerate(cols):
        col.claim(_reader(cls, index, layout))
    for relation in relations:
        relation.claim()
    setattr(cls, _LAYOUT, layout)
    setattr(cls, "__signature__", layout.signature)  # noqa: B010 - a dunder the class body must not define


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


def layout_of(cls: type[object], /) -> Layout:
    """The layout an entity class was declared with (seal reads it); a ``UsageError`` for
    ``Entity`` itself or a class that skipped the class-creation checks."""
    return _layout_of(cls)


# --------------------------------------------------------------------------- instances


def _layout_of(cls: type[object]) -> Layout:
    layout = cls.__dict__.get(_LAYOUT)
    if not isinstance(layout, Layout) and cls is not Entity:
        # A base before Entity whose __init_subclass__ did not call super() skipped the checks.
        bases = ", ".join(base.__qualname__ for base in cls.__bases__)
        raise UsageError(
            f"{cls.__qualname__} derives from {bases}: an entity derives from Entity only",
            entity=cls,
            hint="declare each entity directly on Entity; share code through functions, not "
            "base classes",
        )
    if not isinstance(layout, Layout):
        raise UsageError(
            f"{cls.__qualname__} is the base of entities and cannot be built itself",
            entity=cls,
            hint='declare an entity: `class Order(Entity, table="orders")`',
        )
    return layout


def _state_of(instance: object) -> RowState:
    state: RowState = object.__getattribute__(instance, _STATE)
    return state


def _reader(cls: type[object], index: int, layout: Layout) -> Callable[[object, str], object]:
    spec = layout.specs[index]

    def read_field(instance: object, name: str) -> object:
        stored = read(_state_of(instance), index)
        if stored is UNSET:
            raise UsageError(
                f"{cls.__qualname__}.{name} has no value yet",
                entity=cls,
                field=name,
                hint=_unset_hint(cls, spec),
            )
        return stored

    return read_field


def _unset_hint(cls: type[object], spec: FieldSpec) -> str:
    if spec.kind == "pk":
        return (
            "an identity key exists only after commit: read it from the commit result "
            f"(`result.created({cls.__qualname__})`)"
        )
    if spec.kind == "version":
        return "the version is set when the row is inserted: read it from a loaded row"
    if spec.kind == "parent_fk":
        return (
            f"the parent sets it when the child is added: use the parent's id ({_parent_of(spec)})"
        )
    return "the database fills a server default on insert: read it from a loaded row"


def _parent_of(spec: FieldSpec) -> str:
    """The parent's id for a hint, e.g. ``order.id``; never raises (an error path calls it)."""
    try:
        target = spec.target() if spec.target is not None else None
    except Exception:  # a user lambda on an error path: fall back, never raise
        return "the parent's `id`"
    return f"{target.__name__.lower()}.id" if isinstance(target, type) else "the parent's `id`"


def _init(self: Entity, /, *args: object, **kwargs: object) -> None:
    cls = type(self)
    layout = _layout_of(cls)
    try:
        object.__getattribute__(self, _STATE)
    except AttributeError:
        pass
    else:
        raise UsageError(
            f"{cls.__qualname__}.__init__ was called on an entity that is already built",
            entity=cls,
            hint=f"build a new {cls.__qualname__}(...) instead",
        )
    arguments = declare.bind(cls, layout.signature, args, kwargs)
    source = active_source()
    if source is None:
        name = cls.__qualname__
        raise UsageError(  # ADR-0002 Decision 4's message, word for word
            f"`{name}(...)` needs an active ID source: call it inside a use case or step, or use "
            f"`{name}.stub()` in tests",
            entity=cls,
        )
    values = tuple(
        arguments[name]
        if name in layout.parameters
        else source()
        if spec.kind == "pk" and spec.generated == "uuid7"
        else UNSET
        for name, spec in zip(layout.names, layout.specs, strict=True)
    )
    object.__setattr__(self, _STATE, NewRow(values))


def _eq(self: Entity, other: object, /) -> object:  # bool, or NotImplemented
    if type(other) is not type(self):
        return NotImplemented
    return _state_of(self).values == _state_of(other).values


def _hash(self: Entity, /) -> int:
    cls = type(self)
    layout = _layout_of(cls)
    key = _state_of(self).values[layout.key]
    if key is UNSET:
        raise UsageError(
            f"{cls.__qualname__} has no key yet, so it cannot be hashed",
            entity=cls,
            field=layout.names[layout.key],
            hint="an identity key exists only after commit: identify a new row by the object "
            "itself, not by a set or a dict key",
        )
    return hash((cls, key))


def _repr(self: Entity, /) -> str:
    cls = type(self)
    layout = _layout_of(cls)
    shown = ", ".join(
        f"{name}={value!r}"
        for name, value in zip(layout.names, _state_of(self).values, strict=True)
    )
    return f"{cls.__qualname__}({shown})"


def _setattr(self: Entity, name: str, value: object, /) -> Never:
    raise immutable_field(type(self), name)


def _delattr(self: Entity, name: str, /) -> Never:
    raise immutable_field(type(self), name, verb="deleted")


def _not_copied(self: Entity, /, *args: object) -> Never:
    cls = type(self)
    raise UsageError(
        f"{cls.__qualname__} is an entity: entities are identified by identity and are not "
        "copied or pickled",
        entity=cls,
        hint=f"use the same object, or build a new {cls.__qualname__}(...); a changed row is "
        "a .set(...)",
    )


def _install_entity_members() -> None:
    members: dict[str, object] = {
        "__init__": _init,
        "__eq__": _eq,
        "__hash__": _hash,
        "__repr__": _repr,
        "__setattr__": _setattr,
        "__delattr__": _delattr,
        "__copy__": _not_copied,
        "__deepcopy__": _not_copied,
        "__reduce__": _not_copied,  # pickle's default __reduce_ex__ calls it
        "__replace__": _not_copied,  # copy.replace
        ENTITY_MARKER: True,
    }
    for name, member in members.items():
        setattr(Entity, name, member)


_install_entity_members()
