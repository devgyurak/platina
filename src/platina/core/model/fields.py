"""Field descriptors: ``Col[T]`` declares a field, ``Column[O, T]`` is its class access.

``Order.status`` is a ``Column[Order, OrderStatus]``; ``order.status`` is the ``OrderStatus``
(design section 4.2, ADR-0004). A ``Col`` learns its owner and name from ``__set_name__``. The
class decorator or base that claims the owner (``@value`` now, ``Entity`` and ``@event`` later in
#9) installs how instance values are read, once, at class creation, so the descriptor never asks
which kind of class it sits on.
"""

import annotationlib
import enum
import types
import typing
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, Literal, Never, TypeIs, TypeVar, overload

from platina.core.errors import UsageError
from platina.core.expr.nodes import Expr
from platina.core.expr.refs import ColumnRef
from platina.core.schema.types import EnumAs, Generated

_O_co = TypeVar("_O_co", covariant=True)
_T = TypeVar("_T")


class NoDefault(enum.Enum):
    """The marker for "no default": ``None`` is a default like any other."""

    NO_DEFAULT = enum.auto()


NO_DEFAULT = NoDefault.NO_DEFAULT

type FieldKind = Literal["column", "pk", "fk", "parent_fk", "embedded", "version"]


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """What a field specifier was called with, kept as declared (lambdas unevaluated).

    Seal turns it into the frozen metadata of ``schema``; nothing below ``model`` reads it.
    """

    kind: FieldKind
    default: object = NO_DEFAULT
    server_default: Expr | None = None
    unique: bool = False
    length: int | None = None
    enum_as: EnumAs | None = None
    generated: Generated | None = None
    target: Callable[[], type[object]] | None = None
    prefix: str | None = None


type Reader = Callable[[object, str], object]
"""Reads the value of field ``name`` from an instance of a claimed class."""


class Column(Generic[_O_co, _T]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """Class access of a ``Col[T]`` field declared on ``O`` (``Money.amount``).

    Owner covariant, value invariant, declared rather than inferred: inference follows the members
    present and gets the value parameter wrong while ``Column`` has none that take or return it
    (spike 0009). It exposes no data (no owner, name or reference); the core reads its
    :class:`ColumnRef` through :func:`column_ref`, and lower layers hold only that reference.
    The reference is private by convention and read at run time (``__platina_ref__``). Only a
    field's ``__set_name__`` builds a ``Column``; it is not for users to construct.
    """

    # Private by convention and read at run time: a dunder name, like ``@value``'s class marker,
    # so the core reads it outside this class without a protected-name access.
    __slots__ = ("__platina_ref__",)
    __platina_ref__: ColumnRef  # set once in __init__; __setattr__ rejects every other write

    def __init__(self, ref: ColumnRef, /) -> None:
        object.__setattr__(self, "__platina_ref__", ref)

    def __repr__(self) -> str:
        return f"<Column {_field_label(self.__platina_ref__)}>"

    def __setattr__(self, name: str, value: object, /) -> Never:
        raise _immutable_column(self.__platina_ref__)

    def __delattr__(self, name: str, /) -> Never:
        raise _immutable_column(self.__platina_ref__)


class Col[T]:
    """The annotation of a field: ``amount: Col[Decimal]``.

    Class access gives the field's :class:`Column`, instance access its value. Writing through it
    is a ``UsageError``: snapshots and values are immutable. The ``Col`` object itself is reached
    only by the core (``cls.__dict__[name]``); :meth:`spec` and :meth:`claim` are for it.

    Deleting a field is rejected at run time only: pyright reports ``del m.amount``, mypy accepts it
    (a residual gap, design 8.2).
    """

    __slots__ = ("_column", "_reader", "_ref", "_spec")

    def __init__(self, spec: FieldSpec, /) -> None:
        self._spec = spec
        self._ref: ColumnRef | None = None
        self._column: Column[Any, T] | None = None
        self._reader: Reader | None = None

    def __set_name__(self, owner: type[object], name: str, /) -> None:
        if self._ref is not None:
            raise UsageError(
                f"{owner.__qualname__}.{name} reuses the field object of {_field_label(self._ref)}",
                entity=owner,
                field=name,
                hint="call the field specifier once per field (`a = column()`, `b = column()`)",
            )
        self._ref = ColumnRef(owner, name)
        self._column = Column(self._ref)

    @overload
    def __get__[O](self, instance: None, owner: type[O], /) -> Column[O, T]: ...
    @overload
    def __get__(self, instance: object, owner: type[object] | None = None, /) -> T: ...
    def __get__(self, instance: object | None, owner: type[object] | None = None, /) -> object:
        ref, column, reader = self._ref, self._column, self._reader
        if ref is None or column is None:
            raise UsageError("a Col field was read before its class was created")
        if reader is None:
            raise UsageError(
                f"{_field_label(ref)} is a Col field, but {ref.owner.__qualname__} is not "
                "declared with @value, @event or an Entity base",
                entity=ref.owner,
                field=ref.name,
                hint=f"decorate {ref.owner.__qualname__} with @value or @event, or derive it from Entity",
            )
        if instance is None:
            return column
        return reader(instance, ref.name)

    def __set__(self, instance: Never, value: T, /) -> None:
        raise immutable_field(type(instance), self._name())

    def __delete__(self, instance: object, /) -> None:
        raise immutable_field(type(instance), self._name(), verb="deleted")

    def spec(self) -> FieldSpec:
        """The specifier call this field was declared with."""
        return self._spec

    def claim(self, reader: Reader, /) -> None:
        """Install how instances of the owner are read; called once, at class creation."""
        if self._reader is not None:
            raise UsageError(
                f"{self._label()} is already claimed by its class",
                entity=None if self._ref is None else self._ref.owner,
                field=self._name(),
                hint="a field belongs to the one class that declares it",
            )
        self._reader = reader

    def _name(self) -> str:
        return "?" if self._ref is None else self._ref.name

    def _label(self) -> str:
        return "a Col field" if self._ref is None else _field_label(self._ref)


def is_field(attr: object, /) -> TypeIs[Col[Any]]:
    """Whether a class attribute is a declared field."""
    return isinstance(attr, Col)


def column_ref(column: Column[Any, Any], /) -> ColumnRef:
    """The reference that names ``column`` below ``model`` (AST nodes, operations, metadata)."""
    return column.__platina_ref__


def immutable_field(owner: type[object], name: str, *, verb: str = "assigned") -> UsageError:
    """The error for any write or delete of a declared field or a new attribute."""
    return UsageError(
        f"{owner.__qualname__}.{name} cannot be {verb}: {owner.__qualname__} is immutable",
        entity=owner,
        field=name,
        hint=f"build a new {owner.__qualname__}(...) with the changed value",
    )


def value_type(column: Column[Any, Any], /, *, operation: str) -> object:
    """The value type ``T`` of ``column``'s field, resolved now (design 8.2, #9 decision 2).

    Only the owner's annotations are read, in ``FORWARDREF`` format, so a name that is defined
    later in the module resolves on a later call: nothing is cached. A type whose own name is
    still missing (``Col[Later | None]`` before ``Later`` exists) raises ``UsageError`` at once;
    one whose parameters are missing (``Col[Id[User]]`` before ``User``) is defined.
    """
    ref = column_ref(column)
    annotation = _annotations(ref.owner, annotationlib.Format.FORWARDREF)[ref.name]
    (declared,) = typing.get_args(annotation)
    if _is_defined(declared):
        return declared
    written = _annotations(ref.owner, annotationlib.Format.STRING)[ref.name]
    raise UsageError(
        f"{operation} needs the type of {_field_label(ref)}, which is not defined yet",
        entity=ref.owner,
        field=ref.name,
        details=(("Annotation", written),),
        hint="define the type before this runs, or move the comparison into a lambda that seal "
        "evaluates (Check, Index, @invariant(fields=...))",
    )


def _annotations(owner: type[object], fmt: annotationlib.Format) -> dict[str, Any]:
    return annotationlib.get_annotations(owner, format=fmt)


def _is_defined(tp: object) -> bool:
    """Whether the value type's own name exists: no forward reference at its top level, in an
    ``Annotated`` base or in a member of a top-level union. A name missing deeper
    (``Id[User]``, ``list[Later]``) leaves the value type defined."""
    if typing.get_origin(tp) is typing.Annotated:
        return _is_defined(typing.get_args(tp)[0])
    if isinstance(tp, annotationlib.ForwardRef):
        return False
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        return all(_is_defined(arg) for arg in typing.get_args(tp))
    return True


def _immutable_column(ref: ColumnRef) -> UsageError:
    return UsageError(
        f"the column {_field_label(ref)} cannot be changed",
        entity=ref.owner,
        field=ref.name,
        hint="a class access is read-only; declare fields in the class body",
    )


def _field_label(ref: ColumnRef) -> str:
    return f"{ref.owner.__qualname__}.{ref.name}"
