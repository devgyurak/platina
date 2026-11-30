"""``@value``: an immutable value object whose fields are ``Col[...]`` (design 4.2, ADR-0004).

``Money(amount=Decimal(1))`` is built with the keyword constructor, like entities and events
(ADR-0003 Decision 2), and two values are equal and ordered by their fields in declaration order
(ADR-0003 Decision 5). ``Money.amount`` is a ``Column[Money, Decimal]``, used by embedded paths.

The methods are generated as closures over the field tuple, not with ``dataclasses``: dataclass
would read a ``Col`` class attribute as a default by calling ``__get__(None, cls)``, and the core
cannot compile code (A106). Phase 1a rejects what it does not define yet, when the class is
decorated: string annotations (quoted, or ``from __future__ import annotations``), fields other
than ``column``, server and plain defaults, unhashable defaults (one object would be shared by
every value), fields inherited from a base, methods ``@value`` generates, and ``__post_init__``,
its own or inherited (never called; whether values get a validation hook is #91). A subclass of a
value is rejected when it is defined. A ``__repr__`` the class defines is kept.
"""

import annotationlib
import inspect
import types
import typing
from collections.abc import Callable
from typing import Any, Never, dataclass_transform

from platina.core.errors import UsageError
from platina.core.model.fields import NO_DEFAULT, Col, FieldSpec, immutable_field, is_field
from platina.core.model.specifiers import column
from platina.core.schema.types import VALUE_CLASS_MARKER, is_value_class

_GENERATED = (
    "__init__",
    "__eq__",
    "__hash__",
    "__lt__",
    "__le__",
    "__gt__",
    "__ge__",
    "__setattr__",
    "__delattr__",
    "__init_subclass__",
    "__match_args__",
    "__signature__",
    "__slots__",
)


@dataclass_transform(
    kw_only_default=True, frozen_default=True, order_default=True, field_specifiers=(column,)
)
def value[C](cls: type[C], /) -> type[C]:
    """Declare ``cls`` a value object (``@value class Money: amount: Col[Decimal]``)."""
    _reject_redeclaration(cls)
    names = _fields(cls)
    for name in names:
        col = _field(cls, name)
        col.claim(_read)
    _install(cls, names)
    setattr(cls, VALUE_CLASS_MARKER, True)
    return cls


def _reject_redeclaration(cls: type[object]) -> None:
    if is_value_class(cls):
        raise UsageError(
            f"@value is applied to {cls.__qualname__} twice",
            entity=cls,
            hint="decorate the class once",
        )
    defined = [name for name in _GENERATED if name in cls.__dict__]
    if defined:
        raise UsageError(
            f"{cls.__qualname__} defines {', '.join(defined)}, which @value owns",
            entity=cls,
            hint="remove it: a value's construction, equality, order, storage and immutability "
            "come from its fields",
        )
    hooks = [base for base in cls.__mro__[:-1] if "__post_init__" in base.__dict__]
    if hooks:
        where = "" if hooks[0] is cls else f" from {hooks[0].__qualname__}"
        verb = "defines" if hooks[0] is cls else "inherits"
        raise UsageError(
            f"{cls.__qualname__} {verb} __post_init__{where}, which @value never calls",
            entity=cls,
            hint="remove it: a value has no hook after construction (yet); build only valid "
            "values, or check them where they are made",
        )


def _fields(cls: type[object]) -> tuple[str, ...]:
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
            hint="a value's fields are declared on the value itself",
        )
    written_as = annotationlib.get_annotations(cls, format=annotationlib.Format.STRING)
    for name, annotation in annotations.items():
        if typing.get_origin(annotation) is not Col:
            raise UsageError(
                f"{cls.__qualname__}.{name} is annotated {written_as[name]}, not Col[...]",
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


def _has_quoted_name(tp: object) -> bool:
    """A string inside the annotation: ``Col["Later"]`` (a forward reference without an owner,
    which ``annotationlib`` never evaluates) or ``Col[list["X"]]`` (a plain string)."""
    if isinstance(tp, str):
        return True
    if isinstance(tp, annotationlib.ForwardRef):
        # ``annotationlib`` marks the references it builds for a class's missing names; a quoted
        # string becomes an unmarked one (``Col["Later"]``).
        return not tp.__forward_is_class__
    return any(_has_quoted_name(arg) for arg in typing.get_args(tp))


def _field(cls: type[object], name: str) -> Col[Any]:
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
    if spec.kind != "column":
        raise UsageError(
            f"{cls.__qualname__}.{name} is declared with {spec.kind}(...), which a value "
            "cannot have",
            entity=cls,
            field=name,
            hint="a value's fields are plain columns: `column(...)` or a bare `Col[...]`",
        )
    if spec.server_default is not None:
        raise UsageError(
            f"{cls.__qualname__}.{name} has a server default, which a value cannot have",
            entity=cls,
            field=name,
            hint="a value is complete when it is built: give a default with `column(default=...)`",
        )
    if spec.default is not NO_DEFAULT and not _hashable(spec.default):
        raise UsageError(
            f"{cls.__qualname__}.{name} has an unhashable default "
            f"({type(spec.default).__qualname__}), which every value would share",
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


def _read(instance: object, name: str) -> object:
    return instance.__dict__[name]


def _install(cls: type[object], names: tuple[str, ...]) -> None:
    signature = inspect.Signature(
        [
            inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=_default(cls, name))
            for name in names
        ]
    )

    def fields_of(instance: object) -> tuple[object, ...]:
        stored = instance.__dict__
        return tuple(stored[name] for name in names)

    def __init__(self: object, /, *args: object, **kwargs: object) -> None:
        if self.__dict__:
            raise UsageError(
                f"{cls.__qualname__}.__init__ was called on a value that is already built",
                entity=cls,
                hint=f"build a new {cls.__qualname__}(...) instead",
            )
        try:
            bound = signature.bind(*args, **kwargs)
        except TypeError as error:
            raise TypeError(f"{cls.__qualname__}(): {error}") from None
        bound.apply_defaults()
        self.__dict__.update(bound.arguments)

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
            f"{subclass.__qualname__} subclasses the value {cls.__qualname__}",
            entity=cls,
            hint=f"declare {subclass.__qualname__} as its own @value, or embed {cls.__qualname__} "
            "in it as a field",
        )

    generated: dict[str, object] = {
        "__init__": __init__,
        "__eq__": __eq__,
        "__hash__": __hash__,
        "__lt__": ordering(lambda a, b: a < b),
        "__le__": ordering(lambda a, b: a <= b),
        "__gt__": ordering(lambda a, b: a > b),
        "__ge__": ordering(lambda a, b: a >= b),
        "__setattr__": __setattr__,
        "__delattr__": __delattr__,
        "__signature__": signature,
        "__match_args__": (),
    }
    if "__repr__" not in cls.__dict__:
        generated["__repr__"] = __repr__
    _belongs_to(cls, "__init_subclass__", __init_subclass__)
    generated["__init_subclass__"] = classmethod(__init_subclass__)
    for name, method in generated.items():
        _belongs_to(cls, name, method)
        setattr(cls, name, method)


def _belongs_to(cls: type[object], name: str, method: object) -> None:
    """Name a generated function after the class, as tracebacks and pickling expect."""
    if isinstance(method, types.FunctionType):
        method.__qualname__ = f"{cls.__qualname__}.{name}"
        method.__module__ = cls.__module__


def _default(cls: type[object], name: str) -> object:
    attr = cls.__dict__[name]
    default = attr.spec().default if is_field(attr) else NO_DEFAULT
    return inspect.Parameter.empty if default is NO_DEFAULT else default
