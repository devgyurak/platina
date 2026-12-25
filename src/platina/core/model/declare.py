"""What ``@value``, ``@event`` and ``Entity`` share when they claim a class (design 4.2).

Each declares fields as ``Col[...]`` and rejects, when the class is created or decorated, what
Phase 1a does not define (maintainer, 2026-11-30): string annotations, a quoted type inside
``Col``, an annotation that is not ``Col[...]``, a ``Col`` without an annotation, a plain or an
unhashable default, members the declaration generates, and ``__post_init__`` (own or inherited;
a value or an event has no validation hook, ADR-0016). An entity also declares relations, ``Rel[...]`` and
``Owned[list[...]]``, each with its relation specifier; a value or an event has none. Values and events store their fields in the instance
``__dict__``; entities keep a snapshot state (``core/snapshot``).
"""

import annotationlib
import inspect
import types
import typing
from collections.abc import Callable
from typing import Any, Never

from platina.core.errors import UsageError
from platina.core.model.fields import NO_DEFAULT, Col, FieldSpec, immutable_field, is_field
from platina.core.model.kinds import DeclaringKind, DescriptorKind, FieldKind, RelationKind
from platina.core.model.messages import (
    EVALUABLE,
    RELATION_SHAPES,
    RELATION_SPECIFIER_ON_COL_HINTS,
    RELATION_SPECIFIERS,
    a,
    field_annotation_hint,
    unannotated_hint,
)
from platina.core.model.relations import Owned, Rel, is_relation_field
from platina.core.schema.types import ENTITY_MARKER, is_entity_class


def reject_entity(cls: type[object], decorator: str, /) -> None:
    if is_entity_class(cls):
        raise UsageError(
            f"{decorator} is applied to the entity {cls.__qualname__}",
            entity=cls,
            hint=f"an entity is declared by deriving from Entity only; declare a {decorator} "
            "class of its own",
        )


def reject_generated(cls: type[object], members: tuple[str, ...], owner: str, /) -> None:
    """A member the declaration generates, defined by the class itself."""
    annotated = annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)
    defined = [name for name in members if name in cls.__dict__ or name in annotated]
    if defined:
        raise UsageError(
            f"{cls.__qualname__} defines {', '.join(defined)}, which {owner} owns",
            entity=cls,
            hint="remove it: construction, equality, storage and immutability come from the fields",
        )


def reject_post_init(cls: type[object], owner: str, /) -> None:
    hooks = [base for base in cls.__mro__[:-1] if "__post_init__" in base.__dict__]
    if hooks:
        where = "" if hooks[0] is cls else f" from {hooks[0].__qualname__}"
        verb = "defines" if hooks[0] is cls else "inherits"
        raise UsageError(
            f"{cls.__qualname__} {verb} __post_init__{where}, which {owner} never calls",
            entity=cls,
            hint="remove it: there is no hook after construction (#91); build only valid "
            "objects, or check them where they are made",
        )


def reject_inherited_fields(cls: type[object], kind: DeclaringKind, /) -> None:
    inherited = [
        f"{base.__qualname__}.{name}"
        for base in cls.__mro__[1:]
        for name, attr in base.__dict__.items()
        if is_field(attr)
    ]
    if inherited:
        raise UsageError(
            f"{cls.__qualname__} inherits the field {inherited[0]}",
            entity=cls,
            hint=f"{a(kind)}'s fields are declared on the {kind} itself",
        )


def annotated_fields(cls: type[object], /, *, kind: DeclaringKind) -> tuple[str, ...]:
    """The names of ``cls``'s own fields in declaration order, after the annotation checks;
    with ``relations`` (an entity) ``Rel[...]`` / ``Owned[...]`` are fields too. The rules run
    name by name, so the first mistake in declaration order is the one reported."""
    annotations = annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)
    _reject_string_annotations(cls, annotations)
    written_as = annotationlib.get_annotations(cls, format=annotationlib.Format.STRING)
    for name, annotation in annotations.items():
        _reject_unevaluated(cls, name, annotation, written_as[name])
        _reject_relation_on_record(cls, name, annotation, written_as[name], kind)
        _reject_not_a_field(cls, name, annotation, written_as[name], kind)
        _reject_quoted_name(cls, name, annotation, written_as[name])
    _reject_unannotated(cls, annotations)
    return tuple(annotations)


def _reject_string_annotations(cls: type[object], annotations: dict[str, Any]) -> None:
    written = [name for name, annotation in annotations.items() if isinstance(annotation, str)]
    if written:
        raise UsageError(
            f"{cls.__qualname__}'s annotations are strings (quoted, or "
            "`from __future__ import annotations`)",
            entity=cls,
            field=written[0],
            hint="remove the quotes or the `from __future__ import annotations`: Python 3.14 "
            "evaluates annotations lazily without them",
        )


def _reject_unevaluated(cls: type[object], name: str, annotation: object, written: str) -> None:
    if isinstance(annotation, annotationlib.ForwardRef) and _names_field(written):
        raise _not_evaluated(cls, name, written, annotation)


def _reject_relation_on_record(
    cls: type[object], name: str, annotation: object, written: str, kind: DeclaringKind
) -> None:
    if typing.get_origin(annotation) in (Rel, Owned) and kind != "entity":
        raise UsageError(
            f"{cls.__qualname__}.{name} is annotated {written}: {a(kind)} has no relations",
            entity=cls,
            field=name,
            hint=f"declare relations on an entity; {a(kind)}'s fields are `Col[...]`",
        )


def _reject_not_a_field(
    cls: type[object], name: str, annotation: object, written: str, kind: DeclaringKind
) -> None:
    if typing.get_origin(annotation) not in (Col, Rel, Owned):
        raise UsageError(
            f"{cls.__qualname__}.{name} is annotated {written}, not Col[...]",
            entity=cls,
            field=name,
            hint=field_annotation_hint(kind, name),
        )


def _reject_quoted_name(cls: type[object], name: str, annotation: object, written: str) -> None:
    if _has_quoted_name(annotation):
        raise UsageError(
            f"{cls.__qualname__}.{name} quotes a type inside its annotation ({written})",
            entity=cls,
            field=name,
            hint="remove the quotes: Python 3.14 evaluates annotations lazily, so a name "
            "defined later in the module needs none",
        )


def _reject_unannotated(cls: type[object], annotations: dict[str, Any]) -> None:
    """A ``Col`` or a relation in the class body without an annotation."""
    stray = [
        name
        for name, attr in cls.__dict__.items()
        if (is_field(attr) or is_relation_field(attr)) and name not in annotations
    ]
    if stray:
        raise UsageError(
            f"{cls.__qualname__}.{stray[0]} is a field without an annotation",
            entity=cls,
            field=stray[0],
            hint=unannotated_hint(_descriptor_kind(cls.__dict__[stray[0]]), stray[0]),
        )


def _names_field(written: str) -> bool:
    """Whether the annotation as written is ``Col[...]``, ``Rel[...]`` or ``Owned[...]``
    (``platina.Col[...]`` included)."""
    return written.split("[", 1)[0].rsplit(".", 1)[-1] in ("Col", "Rel", "Owned")


def _not_evaluated(
    cls: type[object], name: str, written: str, annotation: annotationlib.ForwardRef
) -> UsageError:
    """``Col[...]`` (or a relation) that ``annotationlib`` could not evaluate even in part.

    A name defined later inside a shape Python cannot build with a placeholder for it
    (``Col[Annotated[Later, 7] | None]``) turns the whole annotation into one forward reference
    (maintainer, 2026-11-30). Evaluating it names the missing name.
    """
    try:
        annotation.evaluate()
    except NameError as error:
        missing = error.name
    except AttributeError as error:  # `models.User` while `models` is only partly loaded
        missing = error.name
    else:
        missing = None
    undefined = "" if missing is None else f": `{missing}` is not defined yet"
    later = "the name" if missing is None else f"`{missing}`"
    wrapper = written.split("[", 1)[0].rsplit(".", 1)[-1]
    return UsageError(
        f"{cls.__qualname__}.{name}'s annotation {written} could not be evaluated when the class "
        f"was created{undefined}",
        entity=cls,
        field=name,
        hint=f"define {later} before the class, or write the annotation in a form Python "
        f"evaluates in part, such as {EVALUABLE.get(wrapper, EVALUABLE['Col'])}",
    )


def _has_quoted_name(tp: object) -> bool:
    """A string inside the annotation: ``Col["Later"]`` (a forward reference without an owner,
    which ``annotationlib`` never evaluates) or ``Col[list["X"]]`` (a plain string).

    Only the type of an ``Annotated[...]`` is read, and nothing of a ``Literal[...]``: metadata
    and literal values are not types, so ``Col[Annotated[int, "x"]]`` and
    ``Col[Literal["a", "b"]]`` quote nothing (maintainer, 2026-11-30).
    """
    origin = typing.get_origin(tp)
    if origin is typing.Annotated:
        return _has_quoted_name(typing.get_args(tp)[0])
    if origin is typing.Literal:
        return False
    if isinstance(tp, str):
        return True
    if isinstance(tp, annotationlib.ForwardRef):
        # ``annotationlib`` builds the references to a class's missing names marked as class
        # references and with their owner. A quoted string becomes an unmarked one
        # (``Col["Later"]``), or, as the type of ``Annotated``, a marked one without an owner
        # (``Col[Annotated["Later", 7]]``); either is never evaluated. ``getattr``: typeshed
        # lists ``__owner__`` in the slots but does not declare it, so mypy rejects the attribute.
        # The ``later-name`` declaration tests fail if either attribute stops meaning this.
        return not tp.__forward_is_class__ or getattr(tp, "__owner__", None) is None
    return any(_has_quoted_name(arg) for arg in typing.get_args(tp))


def field(
    cls: type[object],
    name: str,
    /,
    *,
    kinds: tuple[FieldKind, ...],
    kind: DeclaringKind,
    server_default: bool,
) -> Col[Any]:
    """The ``Col`` of field ``name``: created for a bare annotation, checked otherwise."""
    attr = cls.__dict__.get(name, NO_DEFAULT)
    if attr is NO_DEFAULT:
        return _created_column(cls, name)
    _reject_relation_specifier(cls, name, attr, kind)
    col = _declared_column(cls, name, attr)
    spec = col.spec()
    _reject_specifier_kind(cls, name, spec, kinds, kind)
    _reject_server_default(cls, name, spec, kind, allowed=server_default)
    _reject_unique(cls, name, spec, kind)
    _reject_both_defaults(cls, name, spec)
    _reject_unhashable_default(cls, name, spec)
    return col


def _created_column(cls: type[object], name: str) -> Col[Any]:
    """The ``Col`` of a bare annotation, set on the class and named."""
    col: Col[Any] = Col(FieldSpec("column"))
    setattr(cls, name, col)
    col.__set_name__(cls, name)
    return col


def _reject_relation_specifier(
    cls: type[object], name: str, attr: object, kind: DeclaringKind
) -> None:
    if is_relation_field(attr):
        raise UsageError(
            f"{cls.__qualname__}.{name} is annotated Col[...] but declared with "
            f"{attr.spec().kind}(...), a relation specifier",
            entity=cls,
            field=name,
            hint=RELATION_SPECIFIER_ON_COL_HINTS[kind],
        )


def _declared_column(cls: type[object], name: str, attr: object) -> Col[Any]:
    """``attr`` itself, after checking it is a field specifier's ``Col`` (not a plain default)."""
    if not is_field(attr):
        raise UsageError(
            f"{cls.__qualname__}.{name} has a plain default",
            entity=cls,
            field=name,
            hint=f"give the default through the field specifier: `{name}: Col[...] = column(default=...)`",
        )
    return attr


def _reject_specifier_kind(
    cls: type[object],
    name: str,
    spec: FieldSpec,
    kinds: tuple[FieldKind, ...],
    kind: DeclaringKind,
) -> None:
    if spec.kind not in kinds:
        allowed = " or ".join(f"`{k}(...)`" for k in kinds)
        raise UsageError(
            f"{cls.__qualname__}.{name} is declared with {spec.kind}(...), which {a(kind)} "
            "cannot have",
            entity=cls,
            field=name,
            hint=f"{a(kind)}'s fields are declared with {allowed} or a bare `Col[...]`",
        )


def _reject_server_default(
    cls: type[object], name: str, spec: FieldSpec, kind: DeclaringKind, *, allowed: bool
) -> None:
    if spec.server_default is not None and not allowed:
        raise UsageError(
            f"{cls.__qualname__}.{name} has a server default, which {a(kind)} cannot have",
            entity=cls,
            field=name,
            hint=f"{a(kind)} is complete when it is built: give a default with `column(default=...)`",
        )


def _reject_unique(cls: type[object], name: str, spec: FieldSpec, kind: DeclaringKind) -> None:
    """Which rows a value may not repeat in is a rule of a table, and only an entity has one."""
    if spec.unique and kind != "entity":
        raise UsageError(
            f"{cls.__qualname__}.{name} has unique=True, which {a(kind)} cannot have",
            entity=cls,
            field=name,
            hint="declare `unique=True` on a column of the entity",
        )


def _reject_both_defaults(cls: type[object], name: str, spec: FieldSpec) -> None:
    if spec.server_default is not None and spec.default is not NO_DEFAULT:
        raise UsageError(
            f"{cls.__qualname__}.{name} has both a default and a server default",
            entity=cls,
            field=name,
            hint="keep one: `column(default=...)` (set by the constructor) or "
            "`column(server_default=...)` (set by the database)",
        )


def _reject_unhashable_default(cls: type[object], name: str, spec: FieldSpec) -> None:
    if spec.default is not NO_DEFAULT and not _hashable(spec.default):
        raise UsageError(
            f"{cls.__qualname__}.{name} has an unhashable default "
            f"({type(spec.default).__qualname__}), which every instance would share",
            entity=cls,
            field=name,
            hint="use an immutable default (a tuple, a frozenset, a value object)",
        )


def _hashable(default: object) -> bool:
    try:
        hash(default)
    except TypeError:
        return False
    return True


def keyword_signature(cls: type[object], names: tuple[str, ...], /) -> inspect.Signature:
    """The keyword-only constructor of ``names``, with each field's default."""
    return inspect.Signature(
        [
            inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=_default(cls, name))
            for name in names
        ]
    )


def _default(cls: type[object], name: str) -> object:
    attr = cls.__dict__[name]
    default = attr.spec().default if is_field(attr) else NO_DEFAULT
    return inspect.Parameter.empty if default is NO_DEFAULT else default


def bind(cls: type[object], signature: inspect.Signature, args: Any, kwargs: Any) -> dict[str, Any]:
    """The constructor's arguments with defaults applied; a ``TypeError`` names the class."""
    try:
        bound = signature.bind(*args, **kwargs)
    except TypeError as error:
        raise TypeError(f"{cls.__qualname__}(): {error}") from None
    bound.apply_defaults()
    return bound.arguments


def name_after(cls: type[object], name: str, member: object, /) -> None:
    """Name a generated function after the class it is set on, as tracebacks and pickling expect."""
    if isinstance(member, types.FunctionType):
        member.__qualname__ = f"{cls.__qualname__}.{name}"
        member.__module__ = cls.__module__


def install(cls: type[object], members: dict[str, object], /) -> None:
    """Set the generated members on ``cls``; each function is named after it."""
    for name, member in members.items():
        name_after(cls, name, member)
        setattr(cls, name, member)


def read_record(instance: object, name: str) -> object:
    """The reader of a value or event field: the instance ``__dict__``."""
    return instance.__dict__[name]


def claim_record(cls: type[object], names: tuple[str, ...], /) -> None:
    for name in names:
        col = cls.__dict__[name]
        if is_field(col):
            col.claim(read_record)


def record_members(
    cls: type[object], names: tuple[str, ...], kind: DeclaringKind, /, *, ordered: bool
) -> dict[str, object]:
    """The generated members of a value or an event, stored in the instance ``__dict__``. Each
    function is built for ``cls`` alone, since :func:`install` names it after the class."""
    signature = keyword_signature(cls, names)
    fields_of = _fields_of(names)
    members: dict[str, object] = {
        "__init__": _record_init(cls, kind, signature),
        "__eq__": _record_eq(fields_of),
        "__hash__": _record_hash(fields_of),
        "__setattr__": _record_setattr(),
        "__delattr__": _record_delattr(),
        "__signature__": signature,
        "__match_args__": (),
    }
    if ordered:
        members |= _record_ordering(fields_of)
    if "__repr__" not in cls.__dict__:
        members["__repr__"] = _record_repr(names, fields_of)
    members["__init_subclass__"] = _record_init_subclass(cls, kind)
    return members


type _FieldsOf = Callable[[object], tuple[object, ...]]


def _fields_of(names: tuple[str, ...]) -> _FieldsOf:
    """The field values of an instance, in declaration order."""

    def fields_of(instance: object) -> tuple[object, ...]:
        stored = instance.__dict__
        return tuple(stored[name] for name in names)

    return fields_of


def _record_init(
    cls: type[object], kind: DeclaringKind, signature: inspect.Signature
) -> Callable[..., None]:
    def __init__(self: object, /, *args: object, **kwargs: object) -> None:
        if self.__dict__:
            raise UsageError(
                f"{cls.__qualname__}.__init__ was called on {a(kind)} that is already built",
                entity=cls,
                hint=f"build a new {cls.__qualname__}(...) instead",
            )
        self.__dict__.update(bind(cls, signature, args, kwargs))

    return __init__


def _record_eq(fields_of: _FieldsOf) -> Callable[[object, object], bool]:
    def __eq__(self: object, other: object, /) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return fields_of(self) == fields_of(other)

    return __eq__


def _record_hash(fields_of: _FieldsOf) -> Callable[[object], int]:
    def __hash__(self: object, /) -> int:
        return hash(fields_of(self))

    return __hash__


def _record_ordering(fields_of: _FieldsOf) -> dict[str, object]:
    """``__lt__`` / ``__le__`` / ``__gt__`` / ``__ge__`` by the field tuple."""

    def ordering(
        compare: Callable[[tuple[object, ...], tuple[object, ...]], bool],
    ) -> Callable[[object, object], object]:
        def method(self: object, other: object, /) -> object:  # bool, or NotImplemented
            if type(other) is not type(self):
                return NotImplemented
            return compare(fields_of(self), fields_of(other))

        return method

    return {
        "__lt__": ordering(lambda a, b: a < b),
        "__le__": ordering(lambda a, b: a <= b),
        "__gt__": ordering(lambda a, b: a > b),
        "__ge__": ordering(lambda a, b: a >= b),
    }


def _record_repr(names: tuple[str, ...], fields_of: _FieldsOf) -> Callable[[object], str]:
    def __repr__(self: object, /) -> str:
        shown = ", ".join(
            f"{name}={value!r}" for name, value in zip(names, fields_of(self), strict=True)
        )
        return f"{type(self).__qualname__}({shown})"

    return __repr__


def _record_setattr() -> Callable[[object, str, object], Never]:
    def __setattr__(self: object, name: str, value: object, /) -> Never:
        raise immutable_field(type(self), name)

    return __setattr__


def _record_delattr() -> Callable[[object, str], Never]:
    def __delattr__(self: object, name: str, /) -> Never:
        raise immutable_field(type(self), name, verb="deleted")

    return __delattr__


def _record_init_subclass(cls: type[object], kind: DeclaringKind) -> classmethod[Any, ..., Never]:
    """A subclass of the record is rejected when it is defined."""

    def __init_subclass__(subclass: type[object], /, **kwargs: object) -> Never:
        raise UsageError(
            f"{subclass.__qualname__} subclasses the {kind} {cls.__qualname__}",
            entity=cls,
            hint=f"declare {subclass.__qualname__} as its own {kind}, or hold "
            f"{cls.__qualname__} in a field",
        )

    name_after(cls, "__init_subclass__", __init_subclass__)
    return classmethod(__init_subclass__)


def relation_names(cls: type[object], names: tuple[str, ...], /) -> tuple[str, ...]:
    """The fields among ``names`` annotated ``Rel[...]`` / ``Owned[...]``, in declaration order."""
    annotations = annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)
    return tuple(name for name in names if typing.get_origin(annotations[name]) in (Rel, Owned))


def relation(cls: type[object], name: str, /) -> Rel[Any] | Owned[Any]:
    """The relation field ``name`` of an entity, checked against its annotation (maintainer,
    2026-11-30): a relation specifier that matches ``Rel`` / ``Owned``, and the shape of ``T`` -
    exactly ``list[E]`` for a collection, one row for ``many_to_one``."""
    annotation = annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)[name]
    written = annotationlib.get_annotations(cls, format=annotationlib.Format.STRING)[name]
    owned = typing.get_origin(annotation) is Owned
    attr = _declared_relation(cls, name, written, owned=owned)
    kind = attr.spec().kind
    _reject_specifier_mismatch(cls, name, written, kind, owned=owned)
    (shape,) = typing.get_args(annotation)
    _reject_list_on_many_to_one(cls, name, written, kind, shape)
    for target in _shape_targets(cls, name, written, kind, shape):
        _reject_entity_base_target(cls, name, written, target)
        _reject_non_entity_target(cls, name, written, target)
    return attr


def _declared_relation(
    cls: type[object], name: str, written: str, *, owned: bool
) -> Rel[Any] | Owned[Any]:
    """The class attribute, after checking it is a relation specifier's ``Rel`` / ``Owned``."""
    attr = cls.__dict__.get(name, NO_DEFAULT)
    if not is_relation_field(attr):
        declared = (
            "no relation specifier"
            if attr is NO_DEFAULT
            else f"{attr.spec().kind}(...), a column specifier"
            if is_field(attr)
            else "a plain default"
        )
        raise UsageError(
            f"{cls.__qualname__}.{name} is annotated {written} but has {declared}",
            entity=cls,
            field=name,
            hint=f"declare it with {RELATION_SPECIFIERS[owned]}",
        )
    return attr


def _reject_specifier_mismatch(
    cls: type[object], name: str, written: str, kind: RelationKind, *, owned: bool
) -> None:
    if owned != (kind == "owns_many"):
        raise UsageError(
            f"{cls.__qualname__}.{name} is annotated {written} but declared with {kind}(...)",
            entity=cls,
            field=name,
            hint="an owned relation is `Owned[list[E]] = owns_many(...)`; a relation that is not "
            "owned is `Rel[...]` with many_to_one(via=...) or one_to_many(...)",
        )


def _reject_list_on_many_to_one(
    cls: type[object], name: str, written: str, kind: RelationKind, shape: object
) -> None:
    if kind == "many_to_one" and any(typing.get_origin(member) is list for member in _rows(shape)):
        raise UsageError(
            f"{cls.__qualname__}.{name} is annotated {written}, but many_to_one(...) is one row",
            entity=cls,
            field=name,
            hint="annotate it `Rel[E]`, or `Rel[E | None]` over a nullable key; the rows that "
            "point here are `Rel[list[E]] = one_to_many(...)`",
        )


def _shape_targets(
    cls: type[object], name: str, written: str, kind: RelationKind, shape: object
) -> tuple[object, ...]:
    """The entity names in ``T``, after checking ``T`` has exactly the shape ``kind`` takes."""
    targets = _one_row(shape) if kind == "many_to_one" else _list_of_one(shape)
    if targets is None:
        exact = RELATION_SHAPES[kind]
        raise UsageError(
            f"{cls.__qualname__}.{name} is annotated {written}, but {kind}(...) takes exactly "
            f"{exact}",
            entity=cls,
            field=name,
            hint=f"annotate it `{exact}`, where E names one entity class: no `Annotated`, union "
            "or alias around it",
        )
    return targets


def _reject_entity_base_target(cls: type[object], name: str, written: str, target: object) -> None:
    if isinstance(target, type) and ENTITY_MARKER in target.__dict__:
        raise UsageError(
            f"{cls.__qualname__}.{name} is annotated {written}, but Entity is the base of "
            "entities, not one",
            entity=cls,
            field=name,
            hint="name the entity class the relation points to",
        )


def _reject_non_entity_target(cls: type[object], name: str, written: str, target: object) -> None:
    if isinstance(target, type) and not is_entity_class(target):
        label = "None" if target is types.NoneType else target.__qualname__
        raise UsageError(
            f"{cls.__qualname__}.{name} is annotated {written}, but {label} is not an entity class",
            entity=cls,
            field=name,
            hint="a relation points to an entity: name its class",
        )


def relation_shape(kind: RelationKind, shape: object, /) -> tuple[object, ...] | None:
    """``(E,)`` when ``shape`` (``T`` of ``Rel[T]`` / ``Owned[T]``) has exactly the shape ``kind``
    takes, else ``None``; seal reruns it on the evaluated annotation."""
    return _one_row(shape) if kind == "many_to_one" else _list_of_one(shape)


def _list_of_one(shape: object) -> tuple[object, ...] | None:
    """``(E,)`` for exactly ``list[E]`` with ``E`` a name, else ``None``."""
    args = typing.get_args(shape)
    exact = type(shape) is types.GenericAlias and typing.get_origin(shape) is list  # not List[E]
    if not exact or len(args) != 1 or not _is_name(args[0]):
        return None
    return args


def _one_row(shape: object) -> tuple[object, ...] | None:
    """``(E,)`` for exactly ``E`` or ``E | None`` with ``E`` a name, else ``None``. A name defined
    after the class keeps the whole ``Later | None`` in one forward reference."""
    if isinstance(shape, annotationlib.ForwardRef):
        parts = [part.strip() for part in shape.__forward_arg__.split("|")]
        names = [part for part in parts if part != "None"]
        one = len(names) == 1 and _is_dotted_name(names[0])  # `None` may repeat, as when evaluated
        return (shape,) if one else None
    if typing.get_origin(shape) in (typing.Union, types.UnionType):
        args = typing.get_args(shape)
        names = [arg for arg in args if arg is not types.NoneType]
        return (names[0],) if len(args) == 2 and len(names) == 1 and _is_name(names[0]) else None
    return (shape,) if _is_name(shape) else None


def _is_name(tp: object) -> bool:
    """A class, or a reference to a name defined later (``Item``, ``models.Item``)."""
    if isinstance(tp, annotationlib.ForwardRef):
        return _is_dotted_name(tp.__forward_arg__)
    return isinstance(tp, type)


def _is_dotted_name(text: str) -> bool:
    return all(part.isidentifier() for part in text.strip().split("."))


def _rows(tp: object) -> tuple[object, ...]:
    """The members of a relation's type, ``Annotated`` stripped and unions flattened."""
    if typing.get_origin(tp) is typing.Annotated:
        return _rows(typing.get_args(tp)[0])
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        return tuple(row for arg in typing.get_args(tp) for row in _rows(arg))
    return (tp,)


def _descriptor_kind(attr: object) -> DescriptorKind:
    return "relation" if is_relation_field(attr) else "column"
