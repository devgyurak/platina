"""What ``@value``, ``@event`` and ``Entity`` share when they claim a class (design 4.2).

Each declares fields as ``Col[...]`` and rejects, when the class is created or decorated, what
Phase 1a does not define (maintainer, 2026-11-30): string annotations, a quoted type inside
``Col``, an annotation that is not ``Col[...]``, a ``Col`` without an annotation, a plain or an
unhashable default, members the declaration generates, and ``__post_init__`` (own or inherited;
whether there is a validation hook is #91). Values and events store their fields in the instance
``__dict__``; entities keep a snapshot state (``core/snapshot``).
"""

import annotationlib
import inspect
import types
import typing
from collections.abc import Callable
from typing import Any, Never

from platina.core.errors import UsageError
from platina.core.model.fields import (
    NO_DEFAULT,
    Col,
    FieldKind,
    FieldSpec,
    immutable_field,
    is_field,
)
from platina.core.schema.types import is_entity_class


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


def reject_inherited_fields(cls: type[object], kind: str, /) -> None:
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
            hint=f"{'an' if kind[0] in 'aeiou' else 'a'} {kind}'s fields are declared on the "
            f"{kind} itself",
        )


def annotated_fields(cls: type[object], /, *, relations_hint: bool = False) -> tuple[str, ...]:
    """The names of ``cls``'s own fields in declaration order, after the annotation checks."""
    annotations = annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)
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
    written_as = annotationlib.get_annotations(cls, format=annotationlib.Format.STRING)
    for name, annotation in annotations.items():
        if isinstance(annotation, annotationlib.ForwardRef) and _names_col(written_as[name]):
            raise _not_evaluated(cls, name, written_as[name], annotation)
        if typing.get_origin(annotation) is not Col:
            # #9's relations part lifts this for Rel[...] / Owned[...] annotations.
            relation = written_as[name].startswith(("Rel[", "Owned["))
            relations = (
                " (relations, Rel / Owned, are not supported yet)"
                if relations_hint and relation
                else ""
            )
            raise UsageError(
                f"{cls.__qualname__}.{name} is annotated {written_as[name]}, not Col[...]"
                f"{relations}",
                entity=cls,
                field=name,
                hint=f"declare the field as `{name}: Col[...]`",
            )
        if _has_quoted_name(annotation):
            raise UsageError(
                f"{cls.__qualname__}.{name} quotes a type inside its annotation "
                f"({written_as[name]})",
                entity=cls,
                field=name,
                hint="remove the quotes: Python 3.14 evaluates annotations lazily, so a name "
                "defined later in the module needs none",
            )
    stray = [
        name for name, attr in cls.__dict__.items() if is_field(attr) and name not in annotations
    ]
    if stray:
        raise UsageError(
            f"{cls.__qualname__}.{stray[0]} is a field without an annotation",
            entity=cls,
            field=stray[0],
            hint=f"annotate it: `{stray[0]}: Col[...] = column(...)`",
        )
    return tuple(annotations)


def _names_col(written: str) -> bool:
    """Whether the annotation as written is ``Col[...]`` (``platina.Col[...]`` included)."""
    return written.split("[", 1)[0].rsplit(".", 1)[-1] == "Col"


def _not_evaluated(
    cls: type[object], name: str, written: str, annotation: annotationlib.ForwardRef
) -> UsageError:
    """``Col[...]`` that ``annotationlib`` could not evaluate even in part.

    A name defined later inside a shape Python cannot build with a placeholder for it
    (``Col[Annotated[Later, 7] | None]``) turns the whole annotation into one forward reference
    (maintainer, 2026-11-30). Evaluating it names the missing name.
    """
    try:
        annotation.evaluate()
    except NameError as error:
        missing = error.name
    else:
        missing = None
    undefined = "" if missing is None else f": `{missing}` is not defined yet"
    later = "the name" if missing is None else f"`{missing}`"
    return UsageError(
        f"{cls.__qualname__}.{name}'s annotation {written} could not be evaluated when the class "
        f"was created{undefined}",
        entity=cls,
        field=name,
        hint=f"define {later} before the class, or write the annotation in a form Python "
        "evaluates in part, such as `Col[Annotated[Later | None, 7]]` rather than "
        "`Col[Annotated[Later, 7] | None]`",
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
    kind: str,
    server_default: bool,
) -> Col[Any]:
    """The ``Col`` of field ``name``: created for a bare annotation, checked otherwise."""
    attr = cls.__dict__.get(name, NO_DEFAULT)
    if attr is NO_DEFAULT:
        col: Col[Any] = Col(FieldSpec("column"))
        setattr(cls, name, col)
        col.__set_name__(cls, name)
        return col
    if not is_field(attr):
        raise UsageError(
            f"{cls.__qualname__}.{name} has a plain default",
            entity=cls,
            field=name,
            hint=f"give the default through the field specifier: `{name}: Col[...] = column(default=...)`",
        )
    spec = attr.spec()
    if spec.kind not in kinds:
        allowed = " or ".join(f"`{k}(...)`" for k in kinds)
        raise UsageError(
            f"{cls.__qualname__}.{name} is declared with {spec.kind}(...), which a {kind} "
            "cannot have",
            entity=cls,
            field=name,
            hint=f"a {kind}'s fields are declared with {allowed} or a bare `Col[...]`",
        )
    if spec.server_default is not None and not server_default:
        raise UsageError(
            f"{cls.__qualname__}.{name} has a server default, which a {kind} cannot have",
            entity=cls,
            field=name,
            hint=f"a {kind} is complete when it is built: give a default with `column(default=...)`",
        )
    if spec.server_default is not None and spec.default is not NO_DEFAULT:
        raise UsageError(
            f"{cls.__qualname__}.{name} has both a default and a server default",
            entity=cls,
            field=name,
            hint="keep one: `column(default=...)` (set by the constructor) or "
            "`column(server_default=...)` (set by the database)",
        )
    if spec.default is not NO_DEFAULT and not _hashable(spec.default):
        raise UsageError(
            f"{cls.__qualname__}.{name} has an unhashable default "
            f"({type(spec.default).__qualname__}), which every instance would share",
            entity=cls,
            field=name,
            hint="use an immutable default (a tuple, a frozenset, a value object)",
        )
    return attr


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
    cls: type[object], names: tuple[str, ...], kind: str, /, *, ordered: bool
) -> dict[str, object]:
    """The generated members of a value or an event, stored in the instance ``__dict__``."""
    signature = keyword_signature(cls, names)

    def fields_of(instance: object) -> tuple[object, ...]:
        stored = instance.__dict__
        return tuple(stored[name] for name in names)

    def __init__(self: object, /, *args: object, **kwargs: object) -> None:
        if self.__dict__:
            raise UsageError(
                f"{cls.__qualname__}.__init__ was called on a {kind} that is already built",
                entity=cls,
                hint=f"build a new {cls.__qualname__}(...) instead",
            )
        self.__dict__.update(bind(cls, signature, args, kwargs))

    def __eq__(self: object, other: object, /) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return fields_of(self) == fields_of(other)

    def __hash__(self: object, /) -> int:
        return hash(fields_of(self))

    def ordering(
        compare: Callable[[tuple[object, ...], tuple[object, ...]], bool],
    ) -> Callable[[object, object], object]:
        def method(self: object, other: object, /) -> object:  # bool, or NotImplemented
            if type(other) is not type(self):
                return NotImplemented
            return compare(fields_of(self), fields_of(other))

        return method

    def __repr__(self: object, /) -> str:
        shown = ", ".join(
            f"{name}={value!r}" for name, value in zip(names, fields_of(self), strict=True)
        )
        return f"{type(self).__qualname__}({shown})"

    def __setattr__(self: object, name: str, value: object, /) -> Never:
        raise immutable_field(type(self), name)

    def __delattr__(self: object, name: str, /) -> Never:
        raise immutable_field(type(self), name, verb="deleted")

    def __init_subclass__(subclass: type[object], /, **kwargs: object) -> Never:
        raise UsageError(
            f"{subclass.__qualname__} subclasses the {kind} {cls.__qualname__}",
            entity=cls,
            hint=f"declare {subclass.__qualname__} as its own {kind}, or hold "
            f"{cls.__qualname__} in a field",
        )

    members: dict[str, object] = {
        "__init__": __init__,
        "__eq__": __eq__,
        "__hash__": __hash__,
        "__setattr__": __setattr__,
        "__delattr__": __delattr__,
        "__signature__": signature,
        "__match_args__": (),
    }
    if ordered:
        members |= {
            "__lt__": ordering(lambda a, b: a < b),
            "__le__": ordering(lambda a, b: a <= b),
            "__gt__": ordering(lambda a, b: a > b),
            "__ge__": ordering(lambda a, b: a >= b),
        }
    if "__repr__" not in cls.__dict__:
        members["__repr__"] = __repr__
    name_after(cls, "__init_subclass__", __init_subclass__)
    members["__init_subclass__"] = classmethod(__init_subclass__)
    return members
