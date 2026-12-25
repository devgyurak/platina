"""Seal stage ①: resolve the entities, values and events of a ``Registry`` and check them.

:func:`seal_entities` is pure: it evaluates the annotations and the specifier lambdas, checks the
declarations against each other, and returns the sealed entity map of ``schema`` (ADR-0001,
ADR-0012, ADR-0014). It raises ``SealError`` at the first violation, in a fixed order: each
entity in registry order (its annotations, its columns, then its relations, then its indexes,
checks and invariants, each in declaration order), each value, each event, then the rules across
classes (names, ownership).

What it checks (design 8.2; #9 comments 7276136550 and 7281900567; ADR-0010; maintainer,
2026-12-01):
- every name in an annotation is defined, and no quoted type is left once it is evaluated;
- every column has a column type (the type mapping), an embedded field is a non-null ``@value``,
  a ``@value`` type on an entity is embedded, ``length`` is on a ``str`` and ``enum_as`` on an
  enum, ``enum_as="native"`` waits for #70, and a value holds no value;
- the keys: the primary key's type follows ``generated``, an ``fk`` / ``parent_fk`` holds the key
  type of the entity its lambda returns, and a ``parent_fk`` is never NULL;
- the relations: the child is exactly the owner of ``target`` / ``order_by``, ``via`` is a key of
  the declaring class referencing the annotated entity, nullability matches, a collection's key
  references the declaring class;
- an event's aggregate is its own non-null ``Id[R]`` column of an aggregate root ``R``;
- table and column names, and the ownership declarations against each other;
- a class reached by a declaration is part of the registry (ADR-0014 point 6);
- the constraints (#9 part E3): an index is a non-empty tuple of the entity's columns and
  orderings - no whole embedded value, no column twice, at most 32 columns - a check a predicate
  over the entity's columns, no index or check twice in one ``Meta``, and ``@invariant(fields=)``
  a non-empty tuple of the entity's columns - a whole embedded value and a path included - with
  no field twice and no parent key, primary key or version column.

A specifier lambda that raises any ``Exception`` becomes a ``SealError`` naming the declaration
and the original exception's type, with the original as ``__cause__`` and the lambda's location.

Seal does no I/O itself. It runs user code - the annotations and the specifier lambdas - so an
import or a side effect in them happens here: a lazily imported name they read is reified then
(PEP 810), and their exceptions become ``SealError``s.
"""

import annotationlib
import typing
from collections.abc import Callable
from functools import partial
from typing import Any, NoReturn, TypeIs

from platina.core.errors import PlatinaError, SealError, UsageError
from platina.core.expr.nodes import Compare, InValues, IsNull, Node
from platina.core.expr.ordering import Ordering
from platina.core.expr.pred import Pred
from platina.core.expr.refs import ColumnRef
from platina.core.model import declare
from platina.core.model.annotations import is_entity, quoted_type, resolved
from platina.core.model.constraints import unprotected
from platina.core.model.event import AGGREGATE, ORDERED
from platina.core.model.fields import Col, FieldSpec, is_field
from platina.core.model.layout import Layout, layout_of
from platina.core.model.locations import location_of
from platina.core.model.messages import FIELD_KIND_NAMES, RELATION_SHAPES, type_name
from platina.core.model.registry import Registry
from platina.core.model.relations import Owned, Rel, is_relation_field
from platina.core.schema import mapping
from platina.core.schema.entities import (
    CheckInfo,
    ColumnInfo,
    ColumnRole,
    EntityInfo,
    EntityMap,
    EventField,
    EventInfo,
    IndexInfo,
    IndexTerm,
    InvariantInfo,
    RelationInfo,
)
from platina.core.schema.types import Id, is_value_class

_MAX_IDENTIFIER = 63
"""PostgreSQL's ``NAMEDATALEN - 1``: a longer identifier is truncated silently."""

_SYSTEM_COLUMNS = frozenset({"tableoid", "xmin", "cmin", "xmax", "cmax", "ctid"})

_MAX_VARCHAR = 10485760
"""PostgreSQL 18.6: ``varchar(n)`` takes ``1 <= n <= 10485760`` (``length for type varchar must be
at least 1`` / ``cannot exceed 10485760``)."""


def seal_entities(registry: Registry, /) -> EntityMap:
    """The sealed entity map of ``registry``; a ``SealError`` at the first violation."""
    seal = _Seal(registry)
    entities = tuple(seal.entity(cls) for cls in registry.entities)
    for cls in registry.values:
        seal.record_columns(cls)
    events = tuple(seal.event(cls) for cls in registry.events)
    for info in entities:
        _check_names(info)
    _check_tables(entities)
    _check_ownership(entities)
    return EntityMap(entities, events)


class _Seal:
    """What one call of :func:`seal_entities` resolves, cached per class."""

    def __init__(self, registry: Registry) -> None:
        self._registry = registry
        self._annotations: dict[type, dict[str, Any]] = {}
        self._records: dict[type, tuple[tuple[str, mapping.ColumnType, bool], ...]] = {}

    # ----------------------------------------------------------------------- entities

    def entity(self, cls: type) -> EntityInfo:
        layout = _layout(cls)
        annotations = self.annotations(cls)
        columns: list[ColumnInfo] = []
        for name, spec in zip(layout.names, layout.specs, strict=True):
            columns.extend(self._columns(cls, name, _col_type(annotations[name]), spec))
        relations = tuple(
            self._relation(cls, name, annotations[name], columns)
            for name in annotations
            if typing.get_origin(annotations[name]) in (Rel, Owned)
        )
        root = next((c.references for c in columns if c.role == "parent_fk"), None)
        indexes = _constraints(
            cls, "index", [(_index(cls, index.columns), index.columns) for index in layout.indexes]
        )
        checks = _constraints(
            cls,
            "check",
            [(_check(cls, check.predicate), check.predicate) for check in layout.checks],
        )
        invariants = tuple(_invariant(cls, name, fields) for name, fields in layout.invariants)
        return EntityInfo(
            cls=cls,
            table=layout.table,
            aggregate_root=layout.aggregate_root,
            key=layout.names[layout.key],
            columns=tuple(columns),
            relations=relations,
            root=root,
            indexes=indexes,
            checks=checks,
            invariants=invariants,
        )

    def _columns(
        self, cls: type, name: str, declared: object, spec: FieldSpec
    ) -> tuple[ColumnInfo, ...]:
        base, nullable = mapping.without_none(declared)
        if spec.kind == "embedded":
            if nullable:
                _fail(
                    cls,
                    name,
                    f"{cls.__qualname__}.{name} is a nullable embedded value "
                    f"({type_name(declared)}), which Phase 1a does not have",
                    "declare it `Col[V] = embedded(prefix=...)` without `| None`",
                )
            if not is_value_class(base):
                _fail(
                    cls,
                    name,
                    f"{cls.__qualname__}.{name} is embedded(...), but {type_name(declared)} is not "
                    "a @value class",
                    "embed a @value class, or declare the column with column()",
                )
            value_cls = _as_type(base)
            self._require(cls, name, value_cls)
            prefix = spec.prefix
            if not isinstance(prefix, str):
                _fail(
                    cls,
                    name,
                    f"{cls.__qualname__}.{name}: embedded(prefix=...) takes a str, not "
                    f"{_label(prefix)}",
                    f'name the columns\' prefix: `embedded(prefix="{name}_")`',
                )
            return tuple(
                ColumnInfo(
                    name=prefix + part,
                    path=(name, part),
                    type=column_type,
                    nullable=part_nullable,
                    role="column",
                    embedded=value_cls,
                )
                for part, column_type, part_nullable in self.record_columns(value_cls)
            )
        if is_value_class(base):
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} has the @value type {type_name(base)} but is not "
                "embedded",
                f'declare it `{name}: Col[{type_name(base)}] = embedded(prefix="{name}_")`',
            )
        if spec.kind == "pk":
            return (self._pk(cls, name, declared, spec),)
        if spec.kind in ("fk", "parent_fk"):
            return (self._key(cls, name, declared, spec),)
        self._require_id_target(cls, name, base)
        if spec.kind == "version" and (nullable or resolved(base) is not int):
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is version_column() declared {type_name(declared)}: "
                "the version is `Col[int]`, never NULL",
                f"declare it `{name}: Col[int] = version_column()`",
            )
        column_type = self._column_type(cls, name, declared, spec)
        role: ColumnRole = "version" if spec.kind == "version" else "column"
        return (
            ColumnInfo(
                name,
                (name,),
                column_type,
                nullable,
                role,
                unique=spec.unique,
                server_default=spec.server_default,
                trigger=spec.trigger,
            ),
        )

    def _column_type(
        self, cls: type, name: str, declared: object, spec: FieldSpec
    ) -> mapping.ColumnType:
        found = mapping.column_type(declared, length=spec.length, enum_as=spec.enum_as)
        if found is None:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} has no column type for {type_name(declared)} in "
                "Phase 1a",
                mapping.no_column_type_hint(declared),
            )
        if spec.length is not None and found.kind != "varchar":
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} takes length=, but {type_name(declared)} is not str",
                "remove length=, or declare the column `Col[str]`",
            )
        length: object = spec.length
        if spec.length is not None and not (
            type(length) is int and 1 <= length <= _MAX_VARCHAR  # not a bool
        ):
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} takes length={_label(length)}: varchar(n) takes an int "
                f"from 1 to {_MAX_VARCHAR}",
                f"declare `length=` with an int from 1 to {_MAX_VARCHAR}, or drop it for text",
            )
        if spec.server_default is not None and found.kind != "timestamptz":
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} takes server_default=server_now(), but "
                f"{type_name(declared)} is not datetime",
                "server_now() fills a datetime column; drop it, or declare `Col[datetime]`",
            )
        if spec.enum_as is not None and found.enum is None:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} takes enum_as=, but {type_name(declared)} is not an "
                "enum",
                "remove enum_as=",
            )
        if found.kind == "enum_native":
            _fail(
                cls,
                name,
                f'{cls.__qualname__}.{name} takes enum_as="native", which needs a PostgreSQL '
                "type that migrations create and extend: not built yet (#70)",
                'store the enum as text: `enum_as="text"` (the default)',
            )
        return found

    def _pk(self, cls: type, name: str, declared: object, spec: FieldSpec) -> ColumnInfo:
        base, nullable = mapping.without_none(declared)
        if spec.generated == "projection":
            return self._read_model_key(cls, name, declared, spec)
        identity = spec.generated == "identity"
        expected = "Col[int]" if identity else f"Col[Id[{cls.__qualname__}]]"
        fits = resolved(base) is int if identity else _id_target(base) is cls
        if nullable or not fits:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is pk(generated={spec.generated!r}) declared "
                f"{type_name(declared)}: the key is {expected}, never NULL",
                f"declare it `{name}: {expected} = pk(generated={spec.generated!r})`",
            )
        column_type = self._column_type(cls, name, declared, spec)
        return ColumnInfo(name, (name,), column_type, False, "pk", generated=spec.generated)

    def _read_model_key(
        self, cls: type, name: str, declared: object, spec: FieldSpec
    ) -> ColumnInfo:
        """The key a projection gives (ADR-0018): of any type whose values are equal in Python
        exactly when they are equal in the database."""
        base, nullable = mapping.without_none(declared)
        self._require_id_target(cls, name, base)
        column_type = self._column_type(cls, name, declared, spec)
        if nullable or column_type.kind in ("double", "numeric"):
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is pk(generated='projection') declared "
                f"{type_name(declared)}: a key is never NULL, a float or a Decimal",
                f"declare it with what one row is about: `{name}: Col[Id[User]]`, `Col[date]`",
            )
        if _layout(cls).aggregate_root:
            _fail(
                cls,
                name,
                f"{cls.__qualname__} is an aggregate root, and its key is given by a projection",
                "remove aggregate_root=True: a read model follows from events and has none",
            )
        return ColumnInfo(name, (name,), column_type, False, "pk", generated="projection")

    def _key(self, cls: type, name: str, declared: object, spec: FieldSpec) -> ColumnInfo:
        target = self.key_target(cls, name, spec)
        base, nullable = mapping.without_none(declared)
        role: ColumnRole = "parent_fk" if spec.kind == "parent_fk" else "fk"
        if role == "parent_fk" and nullable:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is a parent_fk declared {type_name(declared)}: an "
                "owned child always has its root",
                f"declare it without `| None`: `{name}: Col[{type_name(base)}]`",
            )
        target_layout = _layout(target)
        if target_layout.specs[target_layout.key].generated == "projection":
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} points to {target.__qualname__}, a read model whose "
                "rows only projections add",
                "point to the entity the read model is about",
            )
        identity = _identity_key(target)
        expected = "int" if identity else f"Id[{target.__qualname__}]"
        fits = resolved(base) is int if identity else _id_target(base) is target
        if not fits:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is {spec.kind}(lambda: {target.__qualname__}) declared "
                f"{type_name(declared)}, but {target.__qualname__}'s key is {expected}",
                f"declare it `{name}: Col[{expected}]` (or name the entity it points to)",
            )
        column_type = self._column_type(cls, name, declared, spec)
        return ColumnInfo(
            name, (name,), column_type, nullable, role, references=target, unique=spec.unique
        )

    def key_target(self, cls: type, name: str, spec: FieldSpec) -> type:
        """The entity the ``fk`` / ``parent_fk`` lambda of ``cls.name`` returns, checked."""
        fn = spec.target
        if fn is None:  # an fk always has a target; kept for the type checker
            _fail(cls, name, f"{cls.__qualname__}.{name} has no target", "name the entity")
        target = _call(cls, name, f"{spec.kind}(...)", fn)
        if not is_entity(target):
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name}: {spec.kind}(...) returns {_label(target)}, not an "
                "entity class",
                f"return the entity the key points to: `{spec.kind}(lambda: User)`",
                fn,
            )
        entity_cls = _as_type(target)
        self._require(cls, name, entity_cls, fn)
        return entity_cls

    def _require_id_target(self, cls: type, name: str, base: object) -> None:
        """``E`` of an ``Id[E]`` field is an entity of the registry: ``Id[E]`` is an entity's key
        (design 4.2), and ``Id`` has no bound the checkers enforce."""
        target = _id_target(base)
        if target is None:
            return
        if not is_entity(target):
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is declared with Id[{type_name(target)}], but "
                f"{type_name(target)} is not an entity class: Id[E] is the key of an entity",
                "name the entity whose key the field holds, or declare another column type",
            )
        self._require(cls, name, _as_type(target))

    # ----------------------------------------------------------------------- relations

    def _relation(
        self,
        cls: type,
        name: str,
        annotation: object,
        columns: list[ColumnInfo],
    ) -> RelationInfo:
        attr = cls.__dict__[name]
        if not is_relation_field(attr):  # class creation checked it; kept for the type checker
            _fail(cls, name, f"{cls.__qualname__}.{name} is not a relation", "declare it")
        spec = attr.spec()
        (shape,) = typing.get_args(annotation)
        exact = declare.relation_shape(spec.kind, shape)
        if exact is None:  # a name defined after the class hid the shape from class creation
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is annotated {type_name(annotation)}, but "
                f"{spec.kind}(...) takes exactly {RELATION_SHAPES[spec.kind]}",
                f"annotate it `{RELATION_SHAPES[spec.kind]}`, where E names one entity class: no "
                "`Annotated`, union or alias around it",
            )
        (target,) = exact
        nullable = spec.kind == "many_to_one" and mapping.without_none(shape)[1]
        if not is_entity(target):
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} points to {type_name(target)}, which is not an "
                "entity class",
                "a relation points to an entity: name its class",
            )
        entity_cls = _as_type(target)
        self._require(cls, name, entity_cls)
        written = f"{spec.kind}(...)"
        ref = _column_of(cls, name, f"{written} target", spec.target)
        if spec.kind == "many_to_one":
            return self._many_to_one(cls, name, entity_cls, nullable, ref, columns, spec.target)
        if ref.owner is not entity_cls:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is annotated with {entity_cls.__qualname__}, but "
                f"{written} names {ref.owner.__qualname__}.{ref.name}",
                f"name a key of {entity_cls.__qualname__}, or annotate the class that owns it",
                spec.target,
            )
        key_spec = _field_spec(ref)
        expected = "parent_fk" if spec.kind == "owns_many" else "fk"
        if key_spec.kind != expected:
            hint = {
                ("one_to_many", "parent_fk"): "the rows of a parent_fk are owned: declare "
                f"`{name}: Owned[list[{entity_cls.__qualname__}]] = owns_many(...)`",
                ("owns_many", "fk"): "an owned child points to its root with parent_fk(...): "
                f"declare `{ref.name}: Col[...] = parent_fk(lambda: {cls.__qualname__})`",
            }.get(
                (spec.kind, key_spec.kind),
                f"name the {expected}(...) column of {entity_cls.__qualname__} that points to "
                f"{cls.__qualname__}",
            )
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name}: {written} names "
                f"{entity_cls.__qualname__}.{ref.name}, {FIELD_KIND_NAMES[key_spec.kind]}, not "
                f"a {expected}(...) column",
                hint,
                spec.target,
            )
        references = self.key_target(entity_cls, ref.name, key_spec)
        if references is not cls:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name}: {written} names {entity_cls.__qualname__}.{ref.name}, "
                f"which points to {references.__qualname__}, not {cls.__qualname__}",
                f"name the key of {entity_cls.__qualname__} that points to {cls.__qualname__}",
                spec.target,
            )
        order_by = self._order_by(cls, name, entity_cls, spec.order_by)
        return RelationInfo(name, spec.kind, entity_cls, (ref.name,), False, order_by)

    def _many_to_one(
        self,
        cls: type,
        name: str,
        target: type,
        nullable: bool,
        ref: ColumnRef,
        columns: list[ColumnInfo],
        via: Callable[[], object],
    ) -> RelationInfo:
        key = next((c for c in columns if c.path == (ref.name,)), None)
        if ref.owner is not cls or ref.part is not None or key is None or key.references is None:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name}: many_to_one(via=...) names {_ref_label(ref)}, not an "
                f"fk(...) or parent_fk(...) column of {cls.__qualname__}",
                f"name the key of {cls.__qualname__} that points to {target.__qualname__}: "
                f"`many_to_one(via=lambda: {cls.__qualname__}.{target.__qualname__.lower()}_id)`",
                via,
            )
        if key.references is not target:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is annotated with {target.__qualname__}, but "
                f"{cls.__qualname__}.{ref.name} points to {key.references.__qualname__}",
                f"annotate `Rel[{key.references.__qualname__}]`, or name the key that points to "
                f"{target.__qualname__}",
                via,
            )
        if key.nullable != nullable:
            written = f"Rel[{target.__qualname__}{' | None' if nullable else ''}]"
            right = f"Rel[{target.__qualname__}{' | None' if key.nullable else ''}]"
            state = "nullable" if key.nullable else "never NULL"
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} is {written}, but its key {cls.__qualname__}.{ref.name} "
                f"is {state}",
                f"annotate it `{right}`",
                via,
            )
        return RelationInfo(name, "many_to_one", target, (ref.name,), nullable)

    def _order_by(
        self, cls: type, name: str, child: type, fn: Callable[[], object] | None
    ) -> tuple[str, ...] | None:
        if fn is None:
            return None
        ref = _column_of(cls, name, "order_by", fn)
        if ref.owner is not child:
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} orders {child.__qualname__} rows by {_ref_label(ref)}, "
                f"a column of another class",
                f"order by a column of {child.__qualname__}",
                fn,
            )
        if ref.part is None and _field_spec(ref).kind == "embedded":
            _fail(
                cls,
                name,
                f"{cls.__qualname__}.{name} orders by the whole embedded value {_ref_label(ref)}",
                f"order by a part: `order_by=lambda: {child.__qualname__}.{ref.name}.path(...)`",
                fn,
            )
        return (ref.name,) if ref.part is None else (ref.name, ref.part.name)

    # ----------------------------------------------------------------------- values, events

    def record_columns(self, cls: type) -> tuple[tuple[str, mapping.ColumnType, bool], ...]:
        """The columns a ``@value`` class gives an entity that embeds it: ``(field, type,
        nullable)`` per field, checked once."""
        cached = self._records.get(cls)
        if cached is not None:
            return cached
        annotations = self.annotations(cls)
        found: list[tuple[str, mapping.ColumnType, bool]] = []
        for name in annotations:
            attr = cls.__dict__.get(name)
            if not is_field(attr):
                continue
            declared = _col_type(annotations[name])
            base, nullable = mapping.without_none(declared)
            if is_value_class(base):
                _fail(
                    cls,
                    name,
                    f"{cls.__qualname__}.{name} is a value inside a value ({type_name(base)}): an "
                    "embedded path has one level in Phase 1a",
                    f"declare the fields of {type_name(base)} on {cls.__qualname__} itself",
                )
            self._require_id_target(cls, name, base)
            found.append((name, self._column_type(cls, name, declared, attr.spec()), nullable))
        result = tuple(found)
        self._records[cls] = result
        return result

    def event(self, cls: type) -> EventInfo:
        annotations = self.annotations(cls)
        root, key = self._aggregate(cls, annotations)
        fields: list[EventField] = []
        for name in annotations:
            declared = _col_type(annotations[name])
            base, nullable = mapping.without_none(declared)
            if is_value_class(base):
                value = _as_type(base)
                self._require(cls, name, value)
                fields.append(EventField(name, value, None, nullable, self._event_parts(value)))
                continue
            self._require_id_target(cls, name, base)
            column, held = mapping.column_type(declared), mapping.value_class(declared)
            if column is None or held is None:
                _fail(
                    cls,
                    name,
                    f"{cls.__qualname__}.{name} has no column type for {type_name(declared)}: an "
                    "event field is a type of the type mapping or a @value class",
                    mapping.no_column_type_hint(declared),
                )
            fields.append(EventField(name, held, column, nullable))
        ordered: bool = getattr(cls, ORDERED)
        return EventInfo(
            cls, f"{cls.__module__}.{cls.__qualname__}", root, key, tuple(fields), ordered
        )

    def _event_parts(self, value: type) -> tuple[EventField, ...]:
        """The fields of a ``@value`` in an event. ``record_columns`` has refused what has no
        column type."""
        annotations = self.annotations(value)
        return tuple(
            EventField(name, held, column, nullable)
            for name, column, nullable in self.record_columns(value)
            if (held := mapping.value_class(_col_type(annotations[name]))) is not None
        )

    def _aggregate(self, cls: type, annotations: dict[str, Any]) -> tuple[type, str]:
        """The aggregate root and the event's field with its key. V1: the event's own non-null ``Id[R]`` column, ``R`` a registered aggregate root;
        checked before the other fields, so its errors carry the lambda's location."""
        fn: Callable[[], object] = getattr(cls, AGGREGATE)
        ref = _column_of(cls, None, "@event(aggregate=...)", fn)
        if ref.owner is not cls or ref.part is not None:
            _fail(
                cls,
                None,
                f"@event(aggregate=...) of {cls.__qualname__} names {_ref_label(ref)}, not a "
                f"field of {cls.__qualname__}",
                f"name the event's own key field: `aggregate=lambda: {cls.__qualname__}.<field>`",
                fn,
            )
        declared = _col_type(annotations[ref.name])
        base, nullable = mapping.without_none(declared)
        if resolved(base) is int:
            _fail(
                cls,
                ref.name,
                f"{cls.__qualname__}.{ref.name} is the aggregate of {cls.__qualname__} declared "
                f"Col[{type_name(declared)}]: an event of an identity-key root is not supported in "
                "Phase 1a",
                "declare the root with a uuid7 key and the field `Col[Id[Root]]`",
                fn,
            )
        root = _id_target(base)
        if nullable or not isinstance(root, type):
            _fail(
                cls,
                ref.name,
                f"{cls.__qualname__}.{ref.name} is the aggregate of {cls.__qualname__} declared "
                f"{type_name(declared)}: it is the root's key, `Col[Id[Root]]`, never NULL",
                f"declare it `{ref.name}: Col[Id[Root]]`",
                fn,
            )
        root_cls: type = root
        self._require(cls, ref.name, root_cls, fn)
        if is_entity(root_cls) and _identity_key(root_cls):
            _fail(
                cls,
                ref.name,
                f"{cls.__qualname__}'s aggregate {root_cls.__qualname__} has an identity key: an "
                "event of an identity-key root is not supported in Phase 1a",
                "declare the root with a uuid7 key",
                fn,
            )
        if not is_entity(root_cls) or not _layout(root_cls).aggregate_root:
            _fail(
                cls,
                ref.name,
                f"{cls.__qualname__}'s aggregate is {root_cls.__qualname__}, which is not an "
                "entity declared aggregate_root=True",
                f"declare `class {root_cls.__qualname__}(Entity, ..., aggregate_root=True)`, or "
                "name the root's key",
                fn,
            )
        if getattr(cls, ORDERED) and "version" not in {
            spec.kind for spec in _layout(root_cls).specs
        }:
            _fail(
                cls,
                ref.name,
                f"{cls.__qualname__}'s aggregate {root_cls.__qualname__} has no version_column(), "
                "which orders its events",
                f"declare `version: Col[int] = version_column()` on {root_cls.__qualname__}, or "
                "`@event(..., ordered=False)` when the order of its events does not matter",
                fn,
            )
        return root_cls, ref.name

    # ----------------------------------------------------------------------- shared

    def annotations(self, cls: type) -> dict[str, Any]:
        """The evaluated annotations of ``cls``, with no quoted type left (#9 comment
        7276136550)."""
        cached = self._annotations.get(cls)
        if cached is not None:
            return cached
        try:
            found = annotationlib.get_annotations(cls, format=annotationlib.Format.VALUE)
        except Exception as exc:  # any failure to evaluate is the declaration's (decision 8)
            name = getattr(exc, "name", None)
            field = _failing_field(cls)
            raise SealError(
                f"{cls.__qualname__}: an annotation cannot be evaluated: it raised "
                f"{type(exc).__name__}: {exc}",
                entity=cls,
                field=field,
                hint=f"define or import {name} in {cls.__module__}"
                if isinstance(name, str)
                else "make the annotation evaluate",
            ) from exc
        for name, annotation in found.items():
            quoted = quoted_type(annotation, partial(_alias_failed, cls, name))
            if quoted is not None:
                _fail(
                    cls,
                    name,
                    f"{cls.__qualname__}.{name} quotes a type inside its annotation ({quoted!r})",
                    "write the type without quotes; annotations are evaluated lazily, so a name "
                    "defined later needs none",
                )
        self._annotations[cls] = found
        return found

    def _require(
        self, owner: type, field: str | None, cls: type, fn: Callable[[], object] | None = None
    ) -> None:
        """``cls`` is part of the registry (ADR-0014 point 6)."""
        registry = self._registry
        if cls in registry.entities or cls in registry.values or cls in registry.events:
            return
        nested = "." in cls.__qualname__
        hint = (
            f"declare {cls.__qualname__} at module level: a nested or function-local class is "
            "never collected, even when its module is listed"
            if nested
            else f"list its module, {cls.__module__!r}, in App(modules=[...])"
        )
        label = f"{owner.__qualname__}.{field}" if field else owner.__qualname__
        _fail(
            owner,
            field,
            f"{label} names {cls.__qualname__} (module {cls.__module__}), which is not part of "
            "the app",
            hint,
            fn,
        )


# --------------------------------------------------------------------------- constraints

_MAX_INDEX_COLUMNS = 32
"""PostgreSQL 18.6: "cannot use more than 32 columns in an index" (54011) past 32."""


def _index(cls: type, fn: Callable[[], object]) -> IndexInfo:
    """An index of ``Meta.indexes``: a non-empty tuple of the entity's columns and orderings, no
    whole embedded value, no column twice, at most 32 columns (maintainer, 2026-12-01)."""
    owner = cls.__qualname__
    result = _call(cls, None, "Index(...)", fn)
    if not _is_tuple(result):
        _fail(
            cls,
            None,
            f"{owner}: Index(...) returns {_label(result)}, not a tuple",
            "return a tuple: `Index(lambda: (Order.user_id,))`, with the trailing comma",
            fn,
        )
    items = result
    if not items:
        _fail(cls, None, f"{owner}: Index(...) returns no column", "name the indexed columns", fn)
    terms: list[IndexTerm] = []
    for item in items:
        ordering = item if _is_ordering(item) else None
        ref = ordering.ref if ordering is not None else _ref_of(cls, None, "Index(...)", item, fn)
        if ref is None:
            _fail(
                cls,
                None,
                f"{owner}: Index(...) holds {_label(item)}, not a column or a column's .desc()",
                "index columns by class access: `Order.user_id`, `Order.created_at.desc()`",
                fn,
            )
        _require_own(cls, None, "Index(...)", ref, fn)
        if ref.part is None and _field_spec(ref).kind == "embedded":
            _fail(
                cls,
                None,
                f"{owner}: Index(...) holds the whole embedded value {_ref_label(ref)}",
                f"index its parts: `{owner}.{ref.name}.path(...)`",
                fn,
            )
        path = _path(ref)
        if any(term.path == path for term in terms):
            _fail(
                cls,
                None,
                f"{owner}: Index(...) holds {_ref_label(ref)} twice",
                "name each column once: a second one adds nothing to the index",
                fn,
            )
        terms.append(IndexTerm(path, ordering is not None and ordering.descending))
    if len(terms) > _MAX_INDEX_COLUMNS:
        _fail(
            cls,
            None,
            f"{owner}: Index(...) has {len(terms)} columns, more than PostgreSQL's "
            f"{_MAX_INDEX_COLUMNS}",
            f"index at most {_MAX_INDEX_COLUMNS} columns",
            fn,
        )
    return IndexInfo(tuple(terms))


def _check(cls: type, fn: Callable[[], object]) -> CheckInfo:
    """A check of ``Meta.checks``: a predicate over the entity's columns only."""
    owner = cls.__qualname__
    result = _call(cls, None, "Check(...)", fn)
    if not _is_pred(result):
        _fail(
            cls,
            None,
            f"{owner}: Check(...) returns {_label(result)}, not a predicate",
            "return a comparison: `Check(lambda: Order.total.path(Money.amount) >= 0)`",
            fn,
        )
    for ref in _node_refs(result.node):
        _require_own(cls, None, "Check(...)", ref, fn)
    return CheckInfo(result.node)


def _invariant(cls: type, name: str, fn: Callable[[], object]) -> InvariantInfo:
    """An ``@invariant`` method's fields: a non-empty tuple of the entity's columns - a whole
    embedded value and a path included - none that ``.to()`` refuses or the database fills, none
    twice."""
    label = f"{cls.__qualname__}.{name}"
    result = _call(cls, name, "@invariant(fields=...)", fn)
    if not _is_tuple(result):
        _fail(
            cls,
            name,
            f"{label}: @invariant(fields=...) returns {_label(result)}, not a tuple",
            "return a tuple: `fields=lambda: (Order.status,)`, with the trailing comma",
            fn,
        )
    items = result
    if not items:
        _fail(
            cls,
            name,
            f"{label}: @invariant(fields=...) names no field, so there is nothing to protect",
            "name the fields the invariant reads",
            fn,
        )
    paths: list[tuple[str, ...]] = []
    for item in items:
        ref = _ref_of(cls, name, "@invariant(fields=...)", item, fn)
        if ref is None:
            _fail(
                cls,
                name,
                f"{label}: @invariant(fields=...) holds {_label(item)}, not a column",
                "name fields by class access: `fields=lambda: (Order.status, Order.total)`",
                fn,
            )
        _require_own(cls, name, "@invariant(fields=...)", ref, fn)
        refused = unprotected(_field_spec(ref))
        if refused is not None:
            reason, hint = refused
            message = f"{label}: @invariant(fields=...) names {_ref_label(ref)}, {reason}"
            _fail(cls, name, message, hint, fn)
        path = _path(ref)
        overlapping = next((other for other in paths if _overlaps(path, other)), None)
        if overlapping == path:
            _fail(
                cls,
                name,
                f"{label}: @invariant(fields=...) names {_ref_label(ref)} twice",
                "name each field once",
                fn,
            )
        if overlapping is not None:
            _fail(
                cls,
                name,
                f"{label}: @invariant(fields=...) names {_path_label(cls, overlapping)} and "
                f"{_ref_label(ref)}, which overlap (a whole embedded value covers its parts)",
                "name each field once",
                fn,
            )
        paths.append(path)
    return InvariantInfo(name, tuple(paths))


def _constraints[T](
    cls: type, kind: str, found: list[tuple[T, Callable[[], object]]]
) -> tuple[T, ...]:
    """The sealed indexes or checks of one ``Meta``, after rejecting a second identical one (at
    the second one's lambda)."""
    items = [item for item, _ in found]
    for position, (item, fn) in enumerate(found):
        if any(_same(cls, kind, item, earlier, fn) for earlier in items[:position]):
            _fail(
                cls,
                None,
                f"{cls.__qualname__}: Meta declares the same {kind} twice",
                f"keep one: a second identical {kind} adds nothing",
                fn,
            )
    return tuple(items)


def _same(cls: type, kind: str, item: object, other: object, fn: Callable[[], object]) -> bool:
    """``item == other``; a value in a check that cannot be compared (``Decimal("sNaN")``) is a
    ``SealError``."""
    try:
        return bool(item == other)
    except Exception as exc:
        raise SealError(
            f"{cls.__qualname__}: Meta's {kind}s cannot be compared: it raised "
            f"{type(exc).__name__}: {exc}",
            entity=cls,
            hint="use values that compare (a signalling NaN does not)",
            location=location_of(fn),
        ) from exc


def _require_own(
    cls: type, field: str | None, what: str, ref: ColumnRef, fn: Callable[[], object]
) -> None:
    """The column ``ref`` names belongs to ``cls`` (a path's owner is the entity)."""
    if ref.owner is not cls:
        label = f"{cls.__qualname__}.{field}" if field else cls.__qualname__
        _fail(
            cls,
            field,
            f"{label}: {what} names {_ref_label(ref)}, a column of "
            f"{ref.owner.__qualname__}, not of {cls.__qualname__}",
            f"name columns of {cls.__qualname__} only (a part through "
            f"`{cls.__qualname__}.<field>.path(...)`)",
            fn,
        )


def _is_tuple(value: object) -> TypeIs[tuple[object, ...]]:
    return isinstance(value, tuple)


def _is_ordering(value: object) -> TypeIs[Ordering[Any]]:
    return isinstance(value, Ordering)


def _is_pred(value: object) -> TypeIs[Pred[Any]]:
    return isinstance(value, Pred)


def _ref_of(
    cls: type, field: str | None, what: str, item: object, fn: Callable[[], object]
) -> ColumnRef | None:
    """The ``ColumnRef`` of a column's class access, else ``None``; an item whose attribute
    access raises is a ``SealError`` with the original as ``__cause__``, as in
    :func:`_column_of`."""
    if isinstance(item, type):
        return None
    try:
        ref: object = getattr(item, "__platina_ref__", None)
    except Exception as exc:
        label = f"{cls.__qualname__}.{field}" if field else cls.__qualname__
        raise SealError(
            f"{label}: {what} holds {_label(item)}, whose attribute access raised "
            f"{type(exc).__name__}: {exc}",
            entity=cls,
            field=field,
            hint="name columns by class access: `Order.status`",
            location=location_of(fn),
        ) from exc
    return ref if isinstance(ref, ColumnRef) else None


def _path_label(cls: type, path: tuple[str, ...]) -> str:
    if len(path) == 1:
        return f"{cls.__qualname__}.{path[0]}"
    return f"{cls.__qualname__}.{path[0]} (its part {path[1]})"


def _path(ref: ColumnRef) -> tuple[str, ...]:
    return (ref.name,) if ref.part is None else (ref.name, ref.part.name)


def _overlaps(path: tuple[str, ...], other: tuple[str, ...]) -> bool:
    """The same field, or a whole embedded value and one of its parts."""
    return path[0] == other[0] and (len(path) == 1 or len(other) == 1 or path == other)


def _node_refs(node: Node) -> tuple[ColumnRef, ...]:
    """The columns a predicate's node names."""
    if isinstance(node, Compare):
        right = (node.right,) if isinstance(node.right, ColumnRef) else ()
        return (node.left, *right)
    if isinstance(node, (IsNull, InValues)):
        return (node.ref,)
    # Fail closed: a predicate node this does not know (And / Or / Not, which no public syntax gives
    # an index yet, #52) must not pass the owner check unread.
    raise TypeError(f"seal does not read the columns of a {type(node).__qualname__} node")


# --------------------------------------------------------------------------- across classes


def _check_names(info: EntityInfo) -> None:
    cls = info.cls
    if "\x00" in info.table:
        _fail(
            cls,
            None,
            f"{cls.__qualname__}'s table name {info.table!r} holds a NUL character, which no "
            "PostgreSQL identifier can (psycopg's sql.Identifier cuts the name at it silently)",
            "remove the NUL from table=",
        )
    if len(info.table.encode()) > _MAX_IDENTIFIER:
        _fail(
            cls,
            None,
            f"{cls.__qualname__}'s table name {info.table!r} is longer than {_MAX_IDENTIFIER} "
            "bytes, which PostgreSQL truncates silently",
            "choose a shorter table=",
        )
    seen: dict[str, tuple[str, ...]] = {}
    for column in info.columns:
        field = column.path[0]
        if "\x00" in column.name:
            _fail(
                cls,
                field,
                f"{cls.__qualname__}: the column name {column.name!r} holds a NUL character, which "
                "no PostgreSQL identifier can (psycopg's sql.Identifier cuts the name at it "
                "silently)",
                "remove the NUL from embedded(prefix=...)",
            )
        if len(column.name.encode()) > _MAX_IDENTIFIER:
            _fail(
                cls,
                field,
                f"{cls.__qualname__}: the column name {column.name!r} is longer than "
                f"{_MAX_IDENTIFIER} bytes, which PostgreSQL truncates silently",
                "choose a shorter field name or prefix",
            )
        if column.name in _SYSTEM_COLUMNS:
            _fail(
                cls,
                field,
                f"{cls.__qualname__}: the column name {column.name!r} is a PostgreSQL system "
                "column",
                "rename the field or the prefix",
            )
        other = seen.get(column.name)
        if other is not None:
            _fail(
                cls,
                field,
                f"{cls.__qualname__}: {'.'.join(column.path)} and {'.'.join(other)} both map to "
                f"the column {column.name!r}",
                "rename a field or change the embedded prefix",
            )
        seen[column.name] = column.path


def _check_tables(entities: tuple[EntityInfo, ...]) -> None:
    seen: dict[str, type[object]] = {}
    for info in entities:
        other = seen.get(info.table)
        if other is not None:
            _fail(
                info.cls,
                None,
                f"{info.cls.__qualname__} and {other.__qualname__} both declare the table "
                f"{info.table!r}",
                "give each entity its own table=",
            )
        seen[info.table] = info.cls


def _check_ownership(entities: tuple[EntityInfo, ...]) -> None:
    """ADR-0010 proposals 2 and 5: the ownership declarations against each other."""
    named: dict[tuple[type[object], str], list[tuple[type[object], str]]] = {}
    for info in entities:
        owned = [r for r in info.relations if r.kind == "owns_many"]
        for relation in owned:
            named.setdefault((relation.target, relation.key[0]), []).append(
                (info.cls, relation.name)
            )
        parents = [c for c in info.columns if c.role == "parent_fk"]
        if parents:
            if len(parents) > 1:
                _fail(
                    info.cls,
                    parents[1].name,
                    f"{info.cls.__qualname__}.{parents[0].name} and "
                    f"{info.cls.__qualname__}.{parents[1].name} are both parent_fk columns: an "
                    "owned child has one root",
                    "keep one parent_fk; point to other entities with fk(...)",
                )
            if info.aggregate_root:
                _fail(
                    info.cls,
                    parents[0].name,
                    f"{info.cls.__qualname__}.{parents[0].name} is a parent_fk, and "
                    f"{info.cls.__qualname__} is declared aggregate_root=True: an owned child is "
                    "not a root",
                    "remove aggregate_root=True, or make the key an fk(...)",
                )
            if owned:
                _fail(
                    info.cls,
                    owned[0].name,
                    f"{info.cls.__qualname__}.{owned[0].name} is owns_many(...), but "
                    f"{info.cls.__qualname__}.{parents[0].name} is a parent_fk: ownership is one "
                    "level deep",
                    "own the grandchildren from the root, or make them plain entities",
                )
        if owned and not info.aggregate_root:
            _fail(
                info.cls,
                owned[0].name,
                f"{info.cls.__qualname__}.{owned[0].name} is owns_many(...), but "
                f"{info.cls.__qualname__} is not declared aggregate_root=True",
                f"declare `class {info.cls.__qualname__}(Entity, ..., aggregate_root=True)`",
            )
        if owned and info.column(info.key).generated == "identity":
            _fail(
                info.cls,
                owned[0].name,
                f"{info.cls.__qualname__}.{owned[0].name} is owns_many(...) on an identity-key "
                "root, which Phase 1a does not support (ADR-0010)",
                'declare the root\'s key with pk(generated="uuid7")',
            )
    for info in entities:
        for column in info.columns:
            if column.role != "parent_fk":
                continue
            owners = named.get((info.cls, column.name), [])
            if not owners:
                _fail(
                    info.cls,
                    column.name,
                    f"{info.cls.__qualname__}.{column.name} is a parent_fk that no owns_many names",
                    f"declare `owns_many(lambda: {info.cls.__qualname__}.{column.name})` on "
                    f"{_label(column.references)}, or make the key an fk(...)",
                )
            if len(owners) > 1:
                first, second = owners[0], owners[1]
                _fail(
                    second[0],
                    second[1],
                    f"{second[0].__qualname__}.{second[1]} and {first[0].__qualname__}.{first[1]} "
                    f"both own {info.cls.__qualname__} through {column.name}",
                    "an owned child has one owning relation",
                )


# --------------------------------------------------------------------------- helpers


def _fail(
    cls: type[object],
    field: str | None,
    message: str,
    hint: str,
    fn: Callable[[], object] | None = None,
) -> NoReturn:
    raise SealError(
        message,
        entity=cls,
        field=field,
        hint=hint,
        location=None if fn is None else location_of(fn),
    )


def _call(cls: type[object], field: str | None, what: str, fn: Callable[[], object]) -> object:
    """Call a specifier lambda; any ``Exception`` it raises is the declaration's (decision 8)."""
    try:
        return fn()
    except Exception as exc:
        label = f"{cls.__qualname__}.{field}" if field else cls.__qualname__
        hint = "fix the lambda: it runs at seal, when every module of the app is imported"
        detail = str(exc)
        if isinstance(exc, PlatinaError):  # its own message and hint, not its rendered form
            detail = str(exc.args[0]) if exc.args else ""
            hint = exc.hint or hint
        raise SealError(
            f"{label}: {what} raised {type(exc).__name__}: {detail}",
            entity=cls,
            field=field,
            hint=hint,
            location=location_of(fn),
        ) from exc


def _column_of(
    cls: type[object], field: str | None, what: str, fn: Callable[[], object]
) -> ColumnRef:
    """The reference of the column a specifier lambda returns."""
    result = _call(cls, field, what, fn)
    try:
        ref: object = getattr(result, "__platina_ref__", None)
    except Exception as exc:  # the returned object's own attribute access failed (decision 8)
        label = f"{cls.__qualname__}.{field}" if field else cls.__qualname__
        raise SealError(
            f"{label}: {what} returns {_label(result)}, whose attribute access raised "
            f"{type(exc).__name__}: {exc}",
            entity=cls,
            field=field,
            hint="return a column by class access: `lambda: Item.order_id`",
            location=location_of(fn),
        ) from exc
    if not isinstance(ref, ColumnRef):
        label = f"{cls.__qualname__}.{field}" if field else cls.__qualname__
        _fail(
            cls,
            field,
            f"{label}: {what} returns {_label(result)}, not a column",
            "return a column by class access: `lambda: Item.order_id`",
            fn,
        )
    return ref


def _alias_failed(cls: type[object], name: str, alias: str, exc: Exception) -> NoReturn:
    raise SealError(
        f"{cls.__qualname__}.{name}: the type alias {alias} cannot be evaluated: "
        f"it raised {type(exc).__name__}: {exc}",
        entity=cls,
        field=name,
        hint="define the names the alias uses",
    ) from exc


def _layout(cls: type) -> Layout:
    """The layout of an entity class; a class that skipped the class-creation checks (a base
    before ``Entity`` that did not call ``super().__init_subclass__()``) is a ``SealError``."""
    try:
        return layout_of(cls)
    except UsageError as exc:
        raise SealError(
            str(exc), entity=cls, hint=exc.hint or "declare the entity directly on Entity"
        ) from exc


def _identity_key(cls: type) -> bool:
    layout = _layout(cls)
    return layout.specs[layout.key].generated == "identity"


def _col_type(annotation: object) -> object:
    """``T`` of ``Col[T]``."""
    if typing.get_origin(annotation) is Col:
        return typing.get_args(annotation)[0]
    return annotation


def _id_target(base: object) -> object | None:
    """``E`` of ``Id[E]`` (through ``NewType``s), else ``None``."""
    base = resolved(base)
    if typing.get_origin(base) is Id:
        target: object = resolved(typing.get_args(base)[0])
        return target
    return None


def _as_type(base: object) -> type:
    if not isinstance(base, type):  # callers checked it; kept for the type checker
        raise TypeError(base)
    cls: type = base
    return cls


def _field_spec(ref: ColumnRef) -> FieldSpec:
    attr = ref.owner.__dict__.get(ref.name)
    if not is_field(attr):  # a ColumnRef always names a declared field
        raise TypeError(ref)
    return attr.spec()


def _ref_label(ref: ColumnRef) -> str:
    label = f"{ref.owner.__qualname__}.{ref.name}"
    return (
        label
        if ref.part is None
        else f"{label}.path({ref.part.owner.__qualname__}.{ref.part.name})"
    )


def _label(value: object) -> str:
    """A class by name, anything else by its type: user objects' ``repr`` is never called."""
    if isinstance(value, type):
        return value.__qualname__
    if value is None or isinstance(value, (bool, int, str)):
        return repr(value)
    name = type(value).__qualname__
    return f"{'an' if name[:1].lower() in 'aeiou' else 'a'} {name}"


def _failing_field(cls: type[object]) -> str | None:
    """The first field whose annotation fails to evaluate on its own, for the error's ``field``."""
    found = annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)
    for name, annotation in found.items():
        if _evaluation_fails(annotation):
            return name
    return None


def _evaluation_fails(tp: object) -> bool:
    if isinstance(tp, annotationlib.ForwardRef):
        try:
            tp.evaluate()
        except Exception:  # the error itself is reported by the caller
            return True
        return False
    return any(_evaluation_fails(arg) for arg in typing.get_args(tp))
