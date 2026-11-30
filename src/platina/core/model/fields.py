"""Field descriptors: ``Col[T]`` declares a field, ``Column[O, T]`` is its class access.

``Order.status`` is a ``Column[Order, OrderStatus]``; ``order.status`` is the ``OrderStatus``
(design section 4.2, ADR-0004). A ``Col`` learns its owner and name from ``__set_name__``. The
class decorator or base that claims the owner (``@value``, ``@event`` or ``Entity``) installs how
instance values are read, once, at class creation, so the descriptor never asks
which kind of class it sits on.

A ``Column`` is an operand (``Expr[O]``) and builds the field operations: ``.to(value)``,
``.add(delta)`` and the path ``.path(Money.amount)`` into an embedded value. Each checks at the
call what the types cannot see (#9, maintainer 2026-11-30; ADR-0004, ADR-0010).
"""

import enum
import types
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Generic, Never, TypeIs, TypeVar, overload

from platina.core.changes.types import Op, build_op
from platina.core.errors import UsageError
from platina.core.expr.nodes import Node
from platina.core.expr.operand import Expr, is_operand
from platina.core.expr.pred import Pred, UseIsNull
from platina.core.expr.refs import ColumnRef
from platina.core.model.checks import check_value, declared_type, leaf, without_none
from platina.core.model.class_access import ClassAccess
from platina.core.model.comparisons import compare, in_values, null_test
from platina.core.model.kinds import FieldKind
from platina.core.model.messages import field_access, field_label, field_path, type_name, usage
from platina.core.schema.types import EnumAs, Generated, is_entity_class

_O_co = TypeVar("_O_co", covariant=True)
_T = TypeVar("_T")


class NoDefault(enum.Enum):
    """The marker for "no default": ``None`` is a default like any other."""

    NO_DEFAULT = enum.auto()


NO_DEFAULT = NoDefault.NO_DEFAULT


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """What a field specifier was called with, kept as declared (lambdas unevaluated).

    Seal turns it into the frozen metadata of ``schema``; nothing below ``model`` reads it.
    """

    kind: FieldKind
    default: object = NO_DEFAULT
    server_default: Node | None = None
    unique: bool = False
    length: int | None = None
    enum_as: EnumAs | None = None
    generated: Generated | None = None
    target: Callable[[], type[object]] | None = None
    prefix: str | None = None


type Reader = Callable[[object, str], object]
"""Reads the value of field ``name`` from an instance of a claimed class."""


def _column_in(column: Column[Any, Any], /, *values: object) -> Pred[Any]:
    """``Order.status.in_(PAID, SHIPPED)``: the run-time ``Column.in_``. The types require one
    value, so a list is starred (``in_(*skus)``); an empty unpacking is valid here and builds a
    predicate that is always false (maintainer, 2026-12-01). Defined outside the class so that
    both checkers check it (the class shows them the typed signature)."""
    return in_values(column.__platina_ref__, values, _kind)


class Column(ClassAccess[ColumnRef], Expr[_O_co], Generic[_O_co, _T]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """Class access of a ``Col[T]`` field declared on ``O`` (``Money.amount``).

    Owner covariant, value invariant, declared rather than inferred: inference follows the members
    present and gets the value parameter wrong while ``Column`` has none that take or return it
    (spike 0009). It exposes no data (no owner, name or reference); the core reads its
    :class:`ColumnRef` through :func:`column_ref`, and lower layers hold only that reference.
    The reference is private by convention and read at run time (``__platina_ref__``). A field's
    ``__set_name__`` builds its ``Column``, and :meth:`path` builds one for a path into an embedded
    value; it is not for users to construct.
    """

    __slots__ = ()

    # --- the class-access hooks (``ClassAccess``): a column names its dotted path

    def _label(self, ref: ColumnRef, /) -> str:
        return field_label(ref)

    def _not_pickled(self, ref: ColumnRef, /) -> UsageError:
        """A class access is not pickled (maintainer, 2026-12-01): the operations it builds are
        what is serialised, and they hold a ``ColumnRef``."""
        return UsageError(
            f"the column {field_label(ref)} is a class access and is not pickled",
            entity=ref.owner,
            field=field_path(ref),
            hint=f"read it again from its class (`{field_access(ref)}`); what is serialised is the "
            "operation it builds (`Op`)",
        )

    def _not_changed(self, ref: ColumnRef, /) -> UsageError:
        return _immutable_column(ref)

    def to(self, value: _T, /) -> Op[_O_co]:
        """Assign ``value`` (``order.set(Order.status.to(PAID))``).

        ``UsageError`` at the call for a key, a parent key (a child never moves to another
        parent), ``version``, a path into an embedded value (Phase 1a writes the whole value), a
        field of a value or an event (only an entity's row is written) and an operand as the value
        (#9, 2026-11-30).
        """
        ref = self.__platina_ref__
        _reject_record_owner(ref, "to")
        _reject_operand(ref, value, "to")
        if ref.part is not None:
            raise usage(
                ref,
                f"{field_label(ref)} cannot be assigned through a path in Phase 1a",
                f"write the whole value: `{ref.owner.__qualname__}.{ref.name}.to("
                f"{ref.part.owner.__qualname__}(...))`",
            )
        kind = _spec(ref).kind
        if kind == "parent_fk":
            raise usage(
                ref,
                f"{field_label(ref)} is the parent key of an owned child and never changes",
                "a child never moves to another parent: remove it and add a new one under the "
                "other parent",
            )
        if kind == "pk":
            raise usage(
                ref,
                f"{field_label(ref)} is the primary key and never changes",
                "a row keeps its key; insert a new row for a new key",
            )
        if kind == "version":
            raise usage(
                ref,
                f"{field_label(ref)} is the version column, which the engine sets",
                "the engine bumps version on every write; check it with expected_version",
            )
        if value is None:
            _, nullable = without_none(declared_type(ref, operation=f"{field_label(ref)}.to()"))
            if not nullable:
                raise usage(
                    ref,
                    f"{field_label(ref)} is never NULL, so .to(None) cannot be written",
                    "pass a value, or declare the column nullable (`Col[T | None]`)",
                )
        else:
            check_value(ref, value, f"{field_label(ref)}.to()")
        return build_op(ref, "to", value)

    @overload
    def add(self: Column[_O_co, int], delta: int, /) -> Op[_O_co]: ...
    @overload
    def add(self: Column[_O_co, float], delta: float, /) -> Op[_O_co]: ...
    @overload
    def add(self: Column[_O_co, Decimal], delta: Decimal, /) -> Op[_O_co]: ...
    def add(self, delta: object, /) -> Op[_O_co]:
        """Increment by ``delta`` (``Order.stock.add(-1)``, ``Wallet.balance.path(Money.amount).add(x)``).

        Only a column whose value type is exactly ``int``, ``float`` or ``Decimal``: the three
        overloads reject the others by type (spike 0011), and the call rejects what the types
        cannot see - keys, ``version``, a whole embedded value, a nullable number (NULL + n is
        NULL), a field of a value or an event and an operand as the delta (#9, 2026-11-30).
        """
        ref = self.__platina_ref__
        _reject_record_owner(ref, "add")
        _reject_operand(ref, delta, "add")
        kind = _spec(leaf(ref)).kind
        if kind != "column":
            raise usage(
                ref,
                f"{field_label(ref)} cannot be incremented: it is {_KIND_NAMES[kind]}",
                "increment a numeric column (`Order.quantity.add(1)`), or a numeric field of an "
                "embedded value through its path (`Wallet.balance.path(Money.amount).add(...)`)",
            )
        declared = declared_type(ref, operation=f"{field_label(ref)}.add()")
        base, nullable = without_none(declared)
        if not any(base is number for number in _NUMBERS):
            raise usage(
                ref,
                f"{field_label(ref)} cannot be incremented: its type is {type_name(declared)}",
                "only int, float and Decimal columns take .add(); assign other values with .to(...)",
            )
        if nullable:
            raise usage(
                ref,
                f"{field_label(ref)} is nullable, and NULL + n is NULL in SQL",
                "assign the new value with .to(...) after reading it, or declare the column "
                "non-null",
            )
        check_value(ref, delta, f"{field_label(ref)}.add()")
        return build_op(ref, "add", delta)

    def path[U](self, field: Column[_T, U], /) -> Column[_O_co, U]:
        """The field ``field`` of this embedded value: ``Order.total.path(Money.amount)``.

        The receiver must be an ``embedded(...)`` field and ``field`` a field of its value class;
        both are checked at the call (ADR-0004 Decision 2, amended 2026-11-30). A path goes one
        field deep, so a path column has no ``path``.
        """
        ref = self.__platina_ref__
        if ref.part is not None:
            raise usage(
                ref,
                f"{field_label(ref)} is already a path; a path goes one field into an embedded value",
                "use the path itself, or start again from the embedded field",
            )
        if _spec(ref).kind != "embedded":
            raise usage(
                ref,
                f"{field_label(ref)} is not an embedded value, so it has no path",
                "path() reads one field of a value declared with embedded(prefix=...): "
                "`Order.total.path(Money.amount)`",
            )
        if not _is_column(field):
            raise usage(
                ref,
                f"{field_label(ref)}.path() takes a field of the embedded value, not "
                f"{type(field).__qualname__}",
                "pass the value's field by class access: `Order.total.path(Money.amount)`",
            )
        part = field.__platina_ref__
        holder, nullable = without_none(declared_type(ref, operation=f"{field_label(ref)}.path()"))
        if nullable:
            raise usage(
                ref,
                f"{field_label(ref)} is a nullable embedded value, which Phase 1a does not have",
                "declare the embedded value non-null; seal rejects a nullable one (design 8.2)",
            )
        if part.part is not None or not _same(part.owner, holder):
            raise usage(
                ref,
                f"{field_label(part)} is not a field of {type_name(holder)}, the value of "
                f"{field_label(ref)}",
                f"pass a field of {type_name(holder)} by class access",
            )
        result: Column[_O_co, U] = Column(ColumnRef(ref.owner, ref.name, part))
        return result

    # --- comparisons (design 8.2; spike 0008 V-D6) ----------------------------------------
    # A value is exactly ``T``; two columns compare when their value types are equal, up to
    # nullability; ``== None`` / ``!= None`` are typed ``UseIsNull`` (not a predicate). The
    # ``override`` / ``reportIncompatibleMethodOverride`` suppressions are spike 0001 L2:
    # ``__eq__`` / ``__ne__`` return a predicate, not the ``bool`` of ``object``.

    def is_null[U](self: Column[_O_co, U | None], /) -> Pred[_O_co]:
        """``Order.paid_at.is_null()``: only on a nullable column (a type error otherwise)."""
        return null_test(self.__platina_ref__, negated=False, kind_of=_kind)

    def is_not_null[U](self: Column[_O_co, U | None], /) -> Pred[_O_co]:
        """``Order.paid_at.is_not_null()``."""
        return null_test(self.__platina_ref__, negated=True, kind_of=_kind)

    @overload  # type: ignore[override]  # spike 0001 L2: __eq__ does not return bool
    def __eq__(self, other: None, /) -> UseIsNull: ...
    @overload
    def __eq__[O2](self, other: Column[O2, _T], /) -> Pred[_O_co | O2]: ...
    @overload
    def __eq__[O2](self, other: Column[O2, _T | None], /) -> Pred[_O_co | O2]: ...
    @overload
    def __eq__[O2, U](
        self: Column[_O_co, U | None], other: Column[O2, U], /
    ) -> Pred[_O_co | O2]: ...
    @overload
    def __eq__(self, other: _T, /) -> Pred[_O_co]: ...
    def __eq__(self, other: object, /) -> Pred[Any] | UseIsNull:  # pyright: ignore[reportIncompatibleMethodOverride]  # spike 0001 L2
        return compare(self.__platina_ref__, "eq", other, _kind)

    @overload  # type: ignore[override]  # spike 0001 L2: __ne__ does not return bool
    def __ne__(self, other: None, /) -> UseIsNull: ...
    @overload
    def __ne__[O2](self, other: Column[O2, _T], /) -> Pred[_O_co | O2]: ...
    @overload
    def __ne__[O2](self, other: Column[O2, _T | None], /) -> Pred[_O_co | O2]: ...
    @overload
    def __ne__[O2, U](
        self: Column[_O_co, U | None], other: Column[O2, U], /
    ) -> Pred[_O_co | O2]: ...
    @overload
    def __ne__(self, other: _T, /) -> Pred[_O_co]: ...
    def __ne__(self, other: object, /) -> Pred[Any] | UseIsNull:  # pyright: ignore[reportIncompatibleMethodOverride]  # spike 0001 L2
        return compare(self.__platina_ref__, "ne", other, _kind)

    @overload
    def __lt__[O2](self, other: Column[O2, _T], /) -> Pred[_O_co | O2]: ...
    @overload
    def __lt__[O2](self, other: Column[O2, _T | None], /) -> Pred[_O_co | O2]: ...
    @overload
    def __lt__[O2, U](
        self: Column[_O_co, U | None], other: Column[O2, U], /
    ) -> Pred[_O_co | O2]: ...
    @overload
    def __lt__(self, other: _T, /) -> Pred[_O_co]: ...
    def __lt__(self, other: object, /) -> Pred[Any]:
        return compare(self.__platina_ref__, "lt", other, _kind)

    @overload
    def __le__[O2](self, other: Column[O2, _T], /) -> Pred[_O_co | O2]: ...
    @overload
    def __le__[O2](self, other: Column[O2, _T | None], /) -> Pred[_O_co | O2]: ...
    @overload
    def __le__[O2, U](
        self: Column[_O_co, U | None], other: Column[O2, U], /
    ) -> Pred[_O_co | O2]: ...
    @overload
    def __le__(self, other: _T, /) -> Pred[_O_co]: ...
    def __le__(self, other: object, /) -> Pred[Any]:
        return compare(self.__platina_ref__, "le", other, _kind)

    @overload
    def __gt__[O2](self, other: Column[O2, _T], /) -> Pred[_O_co | O2]: ...
    @overload
    def __gt__[O2](self, other: Column[O2, _T | None], /) -> Pred[_O_co | O2]: ...
    @overload
    def __gt__[O2, U](
        self: Column[_O_co, U | None], other: Column[O2, U], /
    ) -> Pred[_O_co | O2]: ...
    @overload
    def __gt__(self, other: _T, /) -> Pred[_O_co]: ...
    def __gt__(self, other: object, /) -> Pred[Any]:
        return compare(self.__platina_ref__, "gt", other, _kind)

    @overload
    def __ge__[O2](self, other: Column[O2, _T], /) -> Pred[_O_co | O2]: ...
    @overload
    def __ge__[O2](self, other: Column[O2, _T | None], /) -> Pred[_O_co | O2]: ...
    @overload
    def __ge__[O2, U](
        self: Column[_O_co, U | None], other: Column[O2, U], /
    ) -> Pred[_O_co | O2]: ...
    @overload
    def __ge__(self, other: _T, /) -> Pred[_O_co]: ...
    def __ge__(self, other: object, /) -> Pred[Any]:
        return compare(self.__platina_ref__, "ge", other, _kind)

    if TYPE_CHECKING:

        def in_(self, value: _T, /, *values: _T) -> Pred[_O_co]:
            """``Order.status.in_(PAID, SHIPPED)``; a list is starred (``in_(*skus)``)."""
            ...

    else:
        in_ = _column_in

    # Unhashable: ``__eq__`` builds predicates. Spelled with an annotation so that pyright sees
    # ``None`` too (``= None`` alone under ``type: ignore`` leaves pyright with ``object``'s).
    __hash__: None = None  # type: ignore[assignment]  # pyright: ignore[reportIncompatibleMethodOverride]  # unhashable on purpose, design 8.2

    def __bool__(self) -> bool:
        """A column has no truth value (maintainer, 2026-12-01): ``if Order.active:`` and
        ``not Order.active`` raise instead of being always true / false."""
        ref = self.__platina_ref__
        access = field_access(ref)
        hint = (
            f"to branch on a value, read it from an instance "
            f"(`{ref.owner.__qualname__.lower()}.{field_path(ref)}`)"
        )
        if _is_bool_column(self):
            hint = f"`not {access}` is `{access} == False` (and `{access} == True`); {hint}"
        raise usage(ref, f"the column {field_label(ref)} has no truth value", hint)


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
                f"{owner.__qualname__}.{name} reuses the field object of {field_label(self._ref)}",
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
                f"{field_label(ref)} is a Col field, but {ref.owner.__qualname__} is not "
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
        return "a Col field" if self._ref is None else field_label(self._ref)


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
    """The value type ``T`` of ``column``'s field, resolved now (:func:`checks.declared_type`).

    A ``Column`` adapter kept for the existing tests; it goes, with those tests, when #9's type
    mapping moves value-type resolution into ``schema``."""
    return declared_type(column_ref(column), operation=operation)


def _immutable_column(ref: ColumnRef) -> UsageError:
    return UsageError(
        f"the column {field_label(ref)} cannot be changed",
        entity=ref.owner,
        field=field_path(ref),
        hint="a class access is read-only; declare fields in the class body",
    )


def _spec(ref: ColumnRef) -> FieldSpec:
    """The specifier record of the field ``ref`` names (not followed into a path)."""
    field = vars(ref.owner).get(ref.name)
    if not is_field(field):
        raise usage(
            ref,
            f"{field_label(ref)} is no longer a declared field of {ref.owner.__qualname__}",
            "the class attribute was replaced or deleted after the class was created; declare "
            "fields in the class body only",
        )
    return field.spec()


def _kind(ref: ColumnRef) -> FieldKind:
    """The kind of the field ``ref`` names: what the comparison bodies ask ``fields``."""
    return _spec(ref).kind


def _reject_operand(ref: ColumnRef, value: object, operation: str) -> None:
    if is_operand(value):
        raise usage(
            ref,
            f"{field_label(ref)}.{operation}() takes a value, not an operand ({type(value).__qualname__})",
            "pass a plain value; a column is never written from another column",
        )


def _reject_record_owner(ref: ColumnRef, operation: str) -> None:
    """Only an entity's row is written: a field of a ``@value`` or an ``@event`` builds no op."""
    if not is_entity_class(ref.owner):
        owner = ref.owner.__qualname__
        raise usage(
            ref,
            f"{field_label(ref)}.{operation}() writes a field of {owner}, which is not an "
            "entity; only an entity's row is written",
            f"build a new {owner} with its constructor; to change an entity's embedded value, "
            "write the whole value (`Order.total.to(Money(...))`)",
        )


# The two helpers below take ``object`` on purpose: they guard callers the types did not stop
# (untyped code), and pyright strict calls the same checks on the typed parameters unnecessary.
def _is_column(value: object) -> TypeIs[Column[Any, Any]]:
    return isinstance(value, Column)


def _same(first: object, second: object) -> bool:
    return first is second


_NUMBERS: tuple[object, ...] = (int, float, Decimal)

_KIND_NAMES: Mapping[FieldKind, str] = types.MappingProxyType(
    {
        "column": "a column",
        "pk": "the primary key",
        "fk": "a foreign key",
        "parent_fk": "the parent key of an owned child",
        "embedded": "a whole embedded value",
        "version": "the version column",
    }
)


def _is_bool_column(column: Column[Any, Any]) -> bool:
    """For a hint only: whether the column holds ``bool`` (never raises)."""
    try:
        declared = value_type(column, operation="bool()")
    except UsageError:
        return False
    return without_none(declared)[0] is bool
