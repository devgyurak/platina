"""The type mapping: one table from a declared type to the values it accepts and its column type.

Both readers of a declared type use it (#9 comment 7283545333, "one table, not two"): the run-time
value check of the comparisons, ``in_``, ``.to()`` and ``.add()`` (:func:`value_class`,
:func:`accepts`) and seal, which gives every field its column type (:func:`column_type`). A type
the table has no row for has no value class and no column type in Phase 1a: the operators reject
it, as seal will; a declaration API for other types is #88. An ``Enum`` with a member value that
is not a ``str`` is one of them: an enum column stores its members' values (maintainer,
2026-12-01). The rows and the database facts behind them are
design 8.2 and spike 0012 (maintainer, 2026-12-01).

A declared type is read as the type checkers read it: ``Annotated`` stripped, a PEP 695 ``type``
alias resolved, unions flattened (``X | None`` is ``X``, nullable), a ``NewType`` as its
supertype. ``ColumnType`` is dialect-neutral: the dialect turns a kind into SQL (#16, #25).
"""

import annotationlib
import enum
import types
import typing
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from platina.core.schema.types import EnumAs, Id, is_value_class

type ColumnKind = typing.Literal[
    "bigint",
    "double",
    "numeric",
    "text",
    "varchar",
    "boolean",
    "date",
    "timestamptz",
    "uuid",
    "enum_text",
    "enum_native",
]
"""What a column stores, without a dialect's spelling (``double`` is PostgreSQL's
``double precision``, ``numeric`` has no precision or scale)."""


@dataclass(frozen=True, slots=True)
class ColumnType:
    """The column a field maps to: its kind, ``length`` for ``varchar``, ``enum`` for an enum."""

    kind: ColumnKind
    length: int | None = None
    enum: type[enum.Enum] | None = None


_SCALARS: typing.Mapping[type, ColumnKind] = types.MappingProxyType(
    {
        int: "bigint",
        float: "double",
        Decimal: "numeric",
        bool: "boolean",
        str: "text",
        date: "date",
        datetime: "timestamptz",
        uuid.UUID: "uuid",
    }
)
NUMBERS: tuple[type, ...] = (int, float, Decimal)
"""The value classes ``.add()`` increments and on which a ``bool`` is not a value."""


def members(tp: object) -> tuple[object, ...]:
    """The members of ``tp`` as the type checkers see it: ``Annotated[...]`` stripped, a PEP 695
    ``type`` alias replaced by its value (``FORWARDREF``) and unions flattened, without
    duplicates; one member for a type that is not a union. A ``type`` alias that refers to itself
    reads as a union of several members, so it has no column type."""
    unique: list[object] = []
    for member in _flatten(tp, frozenset()):
        if not any(member is seen or member == seen for seen in unique):  # no hashing needed
            unique.append(member)
    return tuple(unique)


def _flatten(tp: object, resolving: frozenset[int]) -> tuple[object, ...]:
    if typing.get_origin(tp) is typing.Annotated:
        return _flatten(typing.get_args(tp)[0], resolving)
    if isinstance(tp, typing.TypeAliasType):
        if id(tp) in resolving:  # `type R = R | None`: no column type, not a RecursionError
            return (tp, object)  # two members, not nullable: a real `None` adds that
        value = annotationlib.call_evaluate_function(
            tp.evaluate_value, annotationlib.Format.FORWARDREF
        )
        return _flatten(value, resolving | {id(tp)})
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        return tuple(member for arg in typing.get_args(tp) for member in _flatten(arg, resolving))
    return (tp,)


def without_none(tp: object) -> tuple[object, bool]:
    """``(T, nullable)``: the one member of ``tp`` that is not ``None`` (``tp`` itself when there
    are several), and whether ``None`` is a member."""
    found = members(tp)
    rest = tuple(member for member in found if member is not types.NoneType)
    return (rest[0] if len(rest) == 1 else tp), len(rest) < len(found)


def value_class(declared: object, /) -> type | None:
    """The class a value of the declared type is checked against, or ``None`` when Phase 1a has
    no column type for it: a scalar of the table, ``uuid.UUID`` for an ``Id[E]`` key (stored as a
    plain ``UUID``, #9 decision D3), an ``Enum`` subclass, or a ``@value`` class (embedded)."""
    base = _base(declared)
    if base is None:
        return None
    if base is Id or typing.get_origin(base) is Id:
        return uuid.UUID
    if not isinstance(base, type):
        return None
    cls: type[object] = base
    if issubclass(cls, enum.Enum):
        # No members (`Enum`, `IntEnum`, an abstract base), or a value that is not a str: an enum
        # column stores its members' values as text.
        return cls if len(cls) and _str_values(cls) else None
    if cls in _SCALARS or is_value_class(cls):
        return cls
    return None


def column_type(
    declared: object, /, *, length: int | None = None, enum_as: EnumAs | None = None
) -> ColumnType | None:
    """The column the declared type maps to, or ``None``: no column type, or an embedded
    ``@value`` (seal expands it into its fields' columns). ``length`` applies to ``str`` and
    ``enum_as`` to an enum; seal rejects them elsewhere."""
    cls = value_class(declared)
    if cls is None or is_value_class(cls):
        return None
    if issubclass(cls, enum.Enum):
        kind: ColumnKind = "enum_native" if enum_as == "native" else "enum_text"
        return ColumnType(kind, enum=cls)
    if cls is str and length is not None:
        return ColumnType("varchar", length=length)
    return ColumnType(_SCALARS[cls])


_CLASSES: typing.Mapping[ColumnKind, type] = types.MappingProxyType(
    {**{kind: cls for cls, kind in _SCALARS.items()}, "varchar": str}
)


def class_of(column: ColumnType, /) -> type:
    """The class whose instances ``column`` holds: what :func:`accepts` checks a value against."""
    return column.enum if column.enum is not None else _CLASSES[column.kind]


def accepts(cls: type, value: object, /) -> bool:
    """Whether ``value`` is a value of a column whose value class is ``cls``: a ``bool`` is not a
    number, an ``int`` is a ``float``, a ``date`` column takes exactly a ``date``, and a
    ``datetime`` is aware - ``utcoffset()`` is not ``None`` (a naive value is read in the
    session ``TimeZone``, maintainer 2026-12-01). Values that the database
    cannot store, or would never give back, are none either (#103): an ``int`` too large for a
    ``float``, a text with a NUL or a lone surrogate, and a ``datetime`` whose moment has no year
    from 1 to 9999 in UTC."""
    if isinstance(value, bool) and cls in NUMBERS:
        return False
    if cls is float:
        return isinstance(value, float) or (isinstance(value, int) and _fits_a_float(value))
    if cls is date:
        return isinstance(value, date) and not isinstance(value, datetime)
    if cls is datetime:
        return isinstance(value, datetime) and _offset(value) is not None and _in_utc(value)
    if cls is str:
        return isinstance(value, str) and _storable(value)
    return isinstance(value, cls)


def no_column_type_hint(declared: object, /) -> str:
    """Why ``declared`` has no column type, for a hint: an enum with a value that is not a
    ``str`` gets its own cause."""
    base = _base(declared)
    if isinstance(base, type) and issubclass(base, enum.Enum) and len(base):
        enum_class: type[enum.Enum] = base
        value_types: set[type[object]] = {type(member.value) for member in enum_class}
        example = (
            f" (`Col[{next(iter(value_types)).__qualname__}]`)" if len(value_types) == 1 else ""
        )
        return (
            "an enum column stores its members' values, so they must be str: use a StrEnum, or "
            f"declare the column with the values' type{example}"
        )
    return "declare the field with a column type (the type mapping lists them)"


def mismatch_message(cls: type, value: object, /) -> str:
    """The end of the message for a value ``accepts`` refused: what was expected and given."""
    if cls is datetime and isinstance(value, datetime) and _offset(value) is not None:
        return "takes a datetime from year 1 to year 9999 in UTC"
    if cls is str and isinstance(value, str):
        return "takes no text with a NUL character or a lone surrogate"
    if cls is float and isinstance(value, int) and not isinstance(value, bool):
        return "takes a value of type float, not an int beyond its range"
    if cls is datetime and isinstance(value, datetime):
        return "takes an aware datetime, not a naive one (its utcoffset() is None or fails)"
    return f"takes a value of type {cls.__qualname__}, not {type(value).__qualname__}"


def mismatch_hint(cls: type, value: object, /) -> str:
    """What to pass instead, by cause."""
    if isinstance(value, bool) and cls in NUMBERS:
        return "a bool is not a number here: pass 1 or 0"
    if cls is date and isinstance(value, datetime):
        return (
            "pass a date (`value.date()`): a datetime never equals a date column and is "
            "truncated when stored"
        )
    if cls is datetime and isinstance(value, datetime) and _offset(value) is not None:
        return (
            "the column stores the moment, and it is loaded in UTC: pass one that has a date there"
        )
    if cls is datetime and isinstance(value, datetime):
        return (
            "pass an aware datetime, one whose utcoffset() is not None (e.g. "
            "`value.replace(tzinfo=UTC)`): a naive one is read in the session TimeZone"
        )
    if cls is str and isinstance(value, str):
        return "PostgreSQL cannot store it: remove the character, or store the text encoded"
    if cls is float and isinstance(value, int):
        return "declare the column as Decimal for numbers of this size"
    return f"pass a value of type {cls.__qualname__}"


def _str_values(cls: type[enum.Enum]) -> bool:
    return all(isinstance(member.value, str) for member in cls)


def _offset(value: datetime) -> object:
    """``value.utcoffset()``, or ``None`` when a broken ``tzinfo`` raises instead: a value whose
    offset cannot be read is refused, whatever it raises (maintainer, 2026-12-01)."""
    try:
        return value.utcoffset()
    except Exception:  # any failure of a user tzinfo means "no offset"
        return None


def _in_utc(value: datetime) -> bool:
    try:
        value.astimezone(UTC)
    except OverflowError:
        return False
    return True


def _storable(value: str) -> bool:
    if "\x00" in value:
        return False
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


def _fits_a_float(value: int) -> bool:
    try:
        float(value)
    except OverflowError:
        return False
    return True


def _base(declared: object) -> object | None:
    """The one non-``None`` member of ``declared``, through ``NewType``s; ``None`` for a union of
    several types."""
    found = tuple(member for member in members(declared) if member is not types.NoneType)
    while len(found) == 1 and isinstance(found[0], typing.NewType):
        found = members(found[0].__supertype__)
    return found[0] if len(found) == 1 else None
