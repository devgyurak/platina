"""Declared types and values for the type-mapping tests of #9 part E1
(``platina.core.schema.mapping``: ``value_class``, ``accepts``, ``mismatch_hint``, ``column_type``).

The declared types are grouped by how the one table maps them (#9 comment 7283545333, "one table,
not two"): ``MAPPED`` has a value class and a column type, ``UNMAPPED`` neither (an enum with a
member value that is not a ``str`` among them: ``Level``, ``Rank``, ``Mixed``; an enum column
stores its members' values as text, maintainer 2026-12-01), and ``EMBEDDED`` a value class but no
column type (a ``@value`` class, which seal expands into its fields' columns, E2). ``wrapped``
spells a declared type the other ways the checkers read the same type (``| None``, ``Annotated``,
``NewType``, a PEP 695 alias). ``value_of`` gives the fixed representative value of one kind (chosen to discriminate: an
``int`` that is not a ``bool``, a naive ``datetime``, one with a fixed offset and one with a
``ZoneInfo``, a bare ``date``, a member of each enum, a ``datetime`` holding each broken
``tzinfo``), and ``ACCEPTED_KINDS`` is the documented rule as data: which kinds a column of
each declared type accepts (no ``bool`` for a number, ``int`` promoted to ``float``, an
``IntEnum`` member an ``int``, exactly ``date`` for ``date``, an aware ``datetime`` for
``datetime``, a member for an enum, an instance for a ``@value`` class). Every declared type with
a value class has a row, so a law parametrized over the rows and ``VALUE_KINDS`` is exhaustive.
``declared_id`` names a declared type for a parametrize id. The broken ``tzinfo`` classes make
``utcoffset()`` raise (``NotImplementedError``, ``TypeError``, ``ValueError``, ``RuntimeError``); ``recursive_alias`` builds a PEP 695 alias that refers to itself.
``UNHASHABLE_LITERAL`` is a declared type with an unhashable member (``Literal[[1]] | None``).
``NON_TEXT_ENUM_HINT`` / ``MIXED_ENUM_HINT`` / ``GENERIC_HINT`` are the hints of a type with no
column type: an enum whose values are all ``int``s, an enum of mixed value types, anything else.

This module must not use ``from __future__ import annotations``: the declared types are read at
run time.
"""

import enum
import types
import typing
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any, ForwardRef, Literal, NewType, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from platina import Id
from platina.core.schema.mapping import value_class
from tests.support.comparisons import Color, Hollow, Level, Rank, Slot, SubSlot, Tone
from tests.support.entities import Order
from tests.support.fields import FreshModule, Money, Price

NAIVE = datetime(2026, 12, 1, 12, 0)
AWARE_UTC = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
AWARE_PLUS_NINE = datetime(2026, 12, 1, 21, 0, tzinfo=timezone(timedelta(hours=9)))
AWARE_ZONE = datetime(2026, 12, 1, 21, 0, tzinfo=ZoneInfo("Asia/Seoul"))
DAY = date(2026, 12, 1)
KEY = UUID("01890000-0000-7000-8000-0000000000e1")


class Mixed(Enum):
    """An ``Enum`` with one ``str`` and one ``int`` member value: no value class, no column
    type."""

    WORD = "word"
    NUMBER = 2


class Code(str):
    """A ``str`` subclass that is not an enum: no column type."""

    __slots__ = ()


class Count(int):
    """An ``int`` subclass that is not an enum: no column type."""

    __slots__ = ()


class NoOffset(tzinfo):
    """A ``tzinfo`` whose ``utcoffset`` is ``None``: a ``datetime`` holding it is naive."""

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return None

    def dst(self, dt: datetime | None) -> timedelta | None:
        return None

    def tzname(self, dt: datetime | None) -> str | None:
        return None


NO_OFFSET = datetime(2026, 12, 1, 12, 0, tzinfo=NoOffset())


class Unimplemented(tzinfo):
    """A ``tzinfo`` that overrides nothing: ``utcoffset()`` raises ``NotImplementedError``."""


class RaisingOffset(tzinfo):
    """A ``tzinfo`` whose ``utcoffset`` raises ``TypeError``."""

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        raise TypeError("broken tzinfo")


class OutOfRange(tzinfo):
    """A ``tzinfo`` whose offset is a day: ``datetime.utcoffset()`` raises ``ValueError``."""

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return timedelta(days=1)


class FailingOffset(tzinfo):
    """A ``tzinfo`` whose ``utcoffset`` raises ``RuntimeError``: any exception, not only the
    ones ``datetime`` itself raises, means "no offset"."""

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        raise RuntimeError("broken tzinfo")


class NotADelta(tzinfo):
    """A ``tzinfo`` whose offset is not a ``timedelta``: ``datetime.utcoffset()`` raises
    ``TypeError``."""

    def utcoffset(self, dt: datetime | None) -> Any:
        return 60


BROKEN_TZINFOS: tuple[tzinfo, ...] = (
    Unimplemented(),
    RaisingOffset(),
    OutOfRange(),
    NotADelta(),
    FailingOffset(),
)
"""Every way ``utcoffset()`` raises: a ``datetime`` holding one is not aware."""


def with_tzinfo(zone: tzinfo) -> datetime:
    """``NAIVE`` holding ``zone``."""
    return NAIVE.replace(tzinfo=zone)


_RECURSIVE_SOURCE = """
type Self = Self | None
type Ping = Pong | None
type Pong = Ping | int
type Grows = int | Grows
type Echo = Echo
"""


def recursive_alias(name: str) -> object:
    """A PEP 695 alias that refers to itself, built in a fresh module (a type checker rejects
    it): ``Self`` (``type Self = Self | None``), ``Ping`` (through ``type Pong = Ping | int``),
    ``Grows`` (``type Grows = int | Grows``) or ``Echo`` (``type Echo = Echo``); the last two
    have no ``None`` member."""
    return FreshModule(_RECURSIVE_SOURCE).get(name)


# Built at run time from a type held in a variable, which the checkers do not allow statically.
_new_type: Any = NewType
_alias: Any = typing.TypeAliasType

MAYBE_INT: object = _new_type("MaybeInt", int | None)
"""``NewType("MaybeInt", int | None)``: a ``NewType`` over a union has no column type."""

NESTED_OPTIONAL: object = cast(Any, Annotated[int | str, 7]) | None
"""``Annotated[int | str, 7] | None``: a union inside ``Annotated`` inside a union."""

GHOST_ID: object = cast(Any, Id)[ForwardRef("Ghost")]
"""``Id[ForwardRef('Ghost')]``: the key of an entity that is not defined yet."""

UNHASHABLE_LITERAL: object = cast(Any, Literal)[[1]] | None
"""``Literal[[1]] | None``: a member that cannot be hashed (``hash`` raises ``TypeError``)."""

NON_TEXT_ENUM_HINT = (
    "an enum column stores its members' values, so they must be str: use a StrEnum, or declare "
    "the column with the values' type (`Col[int]`)"
)
"""The hint of an enum whose member values are all ``int``s (``Level``, ``Rank``)."""

MIXED_ENUM_HINT = (
    "an enum column stores its members' values, so they must be str: use a StrEnum, or declare "
    "the column with the values' type"
)
"""The hint of an enum whose member values are of several types (``Mixed``): no example."""

GENERIC_HINT = "declare the field with a column type (the type mapping lists them)"
"""The hint of any other type with no column type."""

MEMBERLESS_ENUMS: tuple[object, ...] = (enum.Enum, enum.IntEnum, enum.StrEnum, enum.Flag, Hollow)
"""Enums without members (the bases and an empty one): neither a value class nor a column type."""

MAPPED: tuple[object, ...] = (
    int,
    float,
    Decimal,
    bool,
    str,
    date,
    datetime,
    UUID,
    Id[Order],
    GHOST_ID,
    Id,
    Color,
    Tone,
)
"""Declared types with both a value class and a column type."""

EMBEDDED: tuple[object, ...] = (Money, Price)
"""Declared types with a value class but no column type: ``@value`` classes (the documented
exception)."""

UNMAPPED: tuple[object, ...] = (
    Literal["a", "b"],
    list[str],
    object,
    Any,
    int | str,
    time,
    timedelta,
    bytes,
    Slot,
    SubSlot,
    Code,
    Count,
    Order,
    MAYBE_INT,
    UNHASHABLE_LITERAL,
    Level,
    Rank,
    Mixed,
    *MEMBERLESS_ENUMS,
)
"""Declared types Phase 1a has no column type for: neither a value class nor a column type."""

ALL_DECLARED: tuple[object, ...] = MAPPED + EMBEDDED + UNMAPPED

_WRAPPERS: Mapping[str, Callable[[Any], object]] = types.MappingProxyType(
    {
        "nullable": lambda tp: tp | None,
        "annotated": lambda tp: Annotated[tp, "meta"],
        "new-type": lambda tp: _new_type("Wrapped", tp),
        "alias": lambda tp: _alias("Wrapped", tp),
        "nullable-alias": lambda tp: _alias("Wrapped", tp | None),
        "annotated-nullable": lambda tp: Annotated[tp | None, "meta"],
    }
)

WRAPPERS: tuple[str, ...] = tuple(_WRAPPERS)


def wrapped(declared: object, wrapper: str) -> object:
    """``declared`` spelled through ``wrapper`` (one of ``WRAPPERS``)."""
    return _WRAPPERS[wrapper](declared)


def declared_id(declared: object) -> str | None:
    """A parametrize id for a declared type: its name, or its ``repr`` for a type that is not a
    class; ``None`` (pytest's default) for a set of kinds, whose ``repr`` is not stable across
    runs."""
    if isinstance(declared, type):
        return declared.__qualname__
    if isinstance(declared, frozenset):
        return None
    return repr(declared)


# --------------------------------------------------------------------------- values by kind

_VALUES: Mapping[str, object] = types.MappingProxyType(
    {
        "int": 7,
        "bool": True,
        "float": 1.5,
        "decimal": Decimal("1.5"),
        "str": "text",
        "bytes": b"text",
        "date": DAY,
        "naive": NAIVE,
        "aware": AWARE_PLUS_NINE,
        "aware-zone": AWARE_ZONE,
        "no-offset": NO_OFFSET,
        "broken-offset-not-implemented": with_tzinfo(Unimplemented()),
        "broken-offset-type-error": with_tzinfo(RaisingOffset()),
        "broken-offset-out-of-range": with_tzinfo(OutOfRange()),
        "broken-offset-not-a-timedelta": with_tzinfo(NotADelta()),
        "broken-offset-runtime-error": with_tzinfo(FailingOffset()),
        "uuid": KEY,
        "color": Color.RED,
        "level": Level.LOW,
        "tone": Tone.SOFT,
        "rank": Rank.FIRST,
        "mixed": Mixed.WORD,
        "money": Money(amount=Decimal(1)),
        "price": Price(amount=Decimal(1)),
    }
)


VALUE_KINDS: tuple[str, ...] = tuple(_VALUES)
"""Every kind of run-time value ``value_of`` gives; each ``broken-offset-*`` kind is a
``datetime`` holding one of ``BROKEN_TZINFOS``."""


def value_of(kind: str) -> object:
    """The fixed representative value of one of ``VALUE_KINDS``."""
    return _VALUES[kind]


ACCEPTED_KINDS: tuple[tuple[object, frozenset[str]], ...] = (
    (int, frozenset({"int", "level"})),
    (float, frozenset({"int", "float", "level"})),
    (Decimal, frozenset({"decimal"})),
    (bool, frozenset({"bool"})),
    (str, frozenset({"str", "tone"})),
    (date, frozenset({"date"})),
    (datetime, frozenset({"aware", "aware-zone"})),
    (UUID, frozenset({"uuid"})),
    (Id[Order], frozenset({"uuid"})),
    (GHOST_ID, frozenset({"uuid"})),
    (Id, frozenset({"uuid"})),
    (Color, frozenset({"color"})),
    (Tone, frozenset({"tone"})),
    (Money, frozenset({"money"})),
    (Price, frozenset({"price"})),
)
"""The documented rule as data: the kinds of value a column of each declared type accepts. One
row per declared type of ``MAPPED`` and ``EMBEDDED``."""


def declared_with_a_row() -> set[object]:
    """The declared types ``ACCEPTED_KINDS`` has a row for."""
    return {declared for declared, _ in ACCEPTED_KINDS}


def mapped_class(declared: object) -> type:
    """``value_class(declared)`` for a declared type the table has a row for."""
    cls = value_class(declared)
    if cls is None:
        raise AssertionError(f"{declared!r} has no row in the type mapping")
    return cls
