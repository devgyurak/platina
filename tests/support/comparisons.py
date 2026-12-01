"""Declarations and builders for the comparison tests of #9 part D (``==`` ... ``>=``, ``in_``,
``is_null()`` / ``is_not_null()``, the truth value and the run-time value check).

The classes live at module level so every test shares them read-only. ``Sheet`` holds one column
per row of the value table (design 8.2): every value type, its nullable variant where a rule
needs one, an ``fk``, an embedded ``Money``, an embedded ``Switch`` (a ``bool`` and a nullable
field reached through a path), the types Phase 1a has no column type for (#9 part E1: a plain
class, ``time``, ``timedelta``, ``bytes``, ``object``, a generic alias, an enum without members
and an enum whose member values are not ``str`` - ``Level``, ``Rank`` - among them; ``bytes``,
``object``, ``list[str]``, ``Level`` and the enum without members also nullable: such a column
takes no operation, ``.to(None)`` and the null tests included, maintainer 2026-12-01) and spellings the
operators read through (an ``Annotated`` ``datetime``, a ``NewType`` of an enum, a ``NewType`` of
``bool``). ``Ledger`` is a second entity for column-against-column comparisons. ``Stamp`` is a
``@value`` and ``Stamped`` an ``@event`` (decision 8: a comparison on their fields is rejected at
the operator). An entity *instance* is built only inside ``installed(...)``, by ``new_ledger``.
``declare_edge`` builds, in a fresh module, the declared types a module-level class cannot spell
(a ``type`` alias to a name defined later, a bare ``Id``, a ``NewType`` over a union, a
``Literal`` of an unhashable value), ``declare_looped`` columns whose type is a ``type`` alias
that refers to itself. ``apply_operator`` runs one of the operators that take a value (the six
comparisons, ``in_`` and ``.to()``) by name.

The truth-value helpers (``truth_by_if`` ...) hold the control flow a test module may not.

This module must not use ``from __future__ import annotations``: ``Entity`` rejects string
annotations (``tests/support/string_annotations.py`` is the module that has that import).
"""

import operator
import types
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum, IntEnum, StrEnum
from typing import Annotated, Any, Literal, NewType
from uuid import UUID

from platina import Col, Entity, Id, column, embedded, event, fk, pk, value
from tests.support.entities import build, constant_source
from tests.support.fields import FreshModule, Money, declare_entity_box

LEDGER_KEY = UUID("01890000-0000-7000-8000-0000000000d1")


class Color(Enum):
    RED = "red"
    BLUE = "blue"


class Shade(Enum):
    """Another enum with a member of the same value as ``Color.RED``."""

    RED = "red"


class Level(IntEnum):
    """An ``IntEnum``: its member values are ``int``s, so a ``Col[Level]`` has no column type (an
    enum column stores its members' values as text, maintainer 2026-12-01); a member is still an
    ``int`` value."""

    LOW = 1
    HIGH = 2


class Rank(Enum):
    """A plain ``Enum`` whose member values are ``int``s: no value class, no column type."""

    FIRST = 1
    SECOND = 2


class Tone(StrEnum):
    SOFT = "soft"
    LOUD = "loud"


class Hollow(Enum):
    """An enum without members: no value class and no column type (#9 part E1)."""


ColorN = NewType("ColorN", Color)
"""A ``NewType`` of an enum: ordering it is ordering an enum column."""

Flag = NewType("Flag", bool)
"""A ``NewType`` of ``bool``: the truth-value hint of its column names ``== False``."""


class Slot:
    """A plain class that is neither a number, a string, a time, an enum nor a value class:
    Phase 1a has no column type for it (#9 part E1)."""


class SubSlot(Slot):
    """A subclass of ``Slot``: no column type either."""


Score = NewType("Score", int)
"""A ``NewType`` of ``int``: its values are checked as ``int``s (the supertype)."""

type Amount = Decimal
type MaybeCount = int | None


@value
class Stamp:
    """A value with a ``Decimal`` field: ``Stamp.amount >= Decimal(1)`` is rejected (decision 8)."""

    amount: Col[Decimal]


@value
class Switch:
    """A value with a ``bool`` field and a nullable one, embedded in ``Sheet`` as ``switch``: the
    hints of ``bool(path)`` and ``path == None`` spell the path's class access."""

    on: Col[bool]
    label: Col[str | None]


@event(aggregate=lambda: Stamped.ledger_id)
class Stamped:
    """An event with a ``Decimal`` field: a comparison on it is rejected (decision 8)."""

    ledger_id: Col[Id[Ledger]]
    amount: Col[Decimal]


class Ledger(Entity, table="ledgers"):
    """The second entity: columns of the same and of other types as ``Sheet``'s."""

    id: Col[Id[Ledger]] = pk()
    count: Col[int] = column()
    ratio: Col[float] = column()
    amount: Col[Decimal] = column()
    color: Col[Color] = column()
    total: Col[Money] = embedded(prefix="total_")


class Sheet(Entity, table="sheets"):
    """One column per value type of the run-time value check (design 8.2)."""

    id: Col[Id[Sheet]] = pk()
    count: Col[int] = column()
    maybe_count: Col[int | None] = column()
    ratio: Col[float] = column()
    maybe_ratio: Col[float | None] = column()
    amount: Col[Decimal] = column()
    maybe_amount: Col[Decimal | None] = column()
    active: Col[bool] = column()
    maybe_active: Col[bool | None] = column()
    name: Col[str] = column()
    maybe_name: Col[str | None] = column()
    day: Col[date] = column()
    maybe_day: Col[date | None] = column()
    at: Col[datetime] = column()
    maybe_at: Col[datetime | None] = column()
    tagged_at: Col[Annotated[datetime, "aware"]] = column()
    color: Col[Color] = column()
    maybe_color: Col[Color | None] = column()
    level: Col[Level] = column()
    maybe_level: Col[Level | None] = column()
    rank: Col[Rank] = column()
    tone: Col[Tone] = column()
    color_n: Col[ColorN] = column()
    hollow: Col[Hollow] = column()
    maybe_hollow: Col[Hollow | None] = column()
    slot: Col[Slot] = column()
    ledger_id: Col[Id[Ledger]] = fk(lambda: Ledger)
    maybe_ledger_id: Col[Id[Ledger] | None] = fk(lambda: Ledger, default=None)
    total: Col[Money] = embedded(prefix="total_")
    switch: Col[Switch] = embedded(prefix="switch_")
    score: Col[Score] = column()
    flag: Col[Flag] = column()
    tagged: Col[Annotated[int, 7]] = column()
    aliased: Col[Amount] = column()
    maybe_aliased: Col[MaybeCount] = column()
    kind: Col[Literal["a", "b"]] = column()
    tags: Col[list[str]] = column()
    maybe_tags: Col[list[str] | None] = column()
    anything: Col[object] = column()
    maybe_anything: Col[object | None] = column()
    loose: Col[Any] = column()
    either: Col[int | str] = column()
    clock: Col[time] = column()
    span: Col[timedelta] = column()
    blob: Col[bytes] = column()
    maybe_blob: Col[bytes | None] = column()


# The six operators as functions, so a test parametrizes over them.
OPERATORS: Mapping[str, Callable[[Any, Any], Any]] = types.MappingProxyType(
    {
        "eq": operator.eq,
        "ne": operator.ne,
        "lt": operator.lt,
        "le": operator.le,
        "gt": operator.gt,
        "ge": operator.ge,
    }
)


def compare(op: str, left: object, right: object) -> Any:
    """``left <op> right`` for one of ``"eq"``, ``"ne"``, ``"lt"``, ``"le"``, ``"gt"``, ``"ge"``."""
    return OPERATORS[op](left, right)


# The operators that take a value, by name: the six comparisons, ``in_`` and ``.to()``.
_VALUE_OPERATORS: Mapping[str, Callable[[Any, Any], Any]] = types.MappingProxyType(
    {
        **OPERATORS,
        "in": lambda column, value: column.in_(value),
        "to": lambda column, value: column.to(value),
    }
)


def apply_operator(use: str, column: object, value: object) -> Any:
    """``column <op> value``, ``column.in_(value)`` or ``column.to(value)`` for ``use`` one of the
    six comparisons' names, ``"in"`` or ``"to"``; the types are erased (the checkers reject the
    calls a test makes to reach the run-time check)."""
    return _VALUE_OPERATORS[use](column, value)


def new_ledger(*, key: UUID = LEDGER_KEY) -> Ledger:
    """A new ``Ledger`` whose key is ``key``, built under an installed ID source."""
    return build(
        lambda: Ledger(
            count=1, ratio=1.0, amount=Decimal(1), color=Color.RED, total=Money(amount=Decimal(1))
        ),
        constant_source(key),
    )


def ledger_key() -> object:
    """The key of a ``Ledger`` built under ``installed(...)``: a stored ``uuid.UUID``."""
    return new_ledger().id


def ghost_box() -> tuple[type[object], Any]:
    """``(Box, Box.inner)`` of a fresh ``class Box(Entity)`` whose ``inner`` is ``Col[Id[Ghost]]``
    and ``Ghost`` is never defined: its value type reads as ``Id[ForwardRef('Ghost')]``."""
    box = declare_entity_box("Id[Ghost]").get("Box")
    return box, box.inner


_EDGE_SOURCE = """
from typing import Literal, NewType

from platina import Col, Entity, Id, pk

type MaybeLater = Later | None
MaybeInt = NewType("MaybeInt", int | None)


class Edge(Entity, table="edges"):
    id: Col[Id[Edge]] = pk()
    maybe_later: Col[MaybeLater]
    bare_id: Col[Id]
    maybe_int: Col[MaybeInt]
    unhashable: Col[Literal[[1]] | None]
"""


_LOOPED_SOURCE = """
from platina import Col, Entity, Id, pk

type Rec = Rec | None
type Grows = int | Grows
type Echo = Echo
type Ping = Pong | None
type Pong = Ping | int


class Looped(Entity, table="loops"):
    id: Col[Id[Looped]] = pk()
    rec: Col[Rec]
    grows: Col[Grows]
    echo: Col[Echo]
    ping: Col[Ping]
"""


def declare_looped() -> FreshModule:
    """A fresh module with ``class Looped(Entity)`` whose columns are typed by aliases that refer
    to themselves (a type checker rejects them, hence source text): ``rec: Col[Rec]`` with
    ``type Rec = Rec | None`` and ``ping: Col[Ping]`` with ``type Ping = Pong | None``,
    ``type Pong = Ping | int`` (both with a real ``None``), ``grows: Col[Grows]`` with
    ``type Grows = int | Grows`` and ``echo: Col[Echo]`` with ``type Echo = Echo`` (no ``None``:
    not nullable)."""
    return FreshModule(_LOOPED_SOURCE)


def declare_edge() -> FreshModule:
    """A fresh module with ``class Edge(Entity)`` whose declared types the value check reads at
    its edges: ``maybe_later: Col[MaybeLater]`` with ``type MaybeLater = Later | None`` and
    ``Later`` not defined yet (``define("Later", ...)`` defines it), ``bare_id: Col[Id]``,
    ``maybe_int: Col[MaybeInt]`` with ``MaybeInt = NewType("MaybeInt", int | None)`` and
    ``unhashable: Col[Literal[[1]] | None]``. Source text, because a type checker rejects a
    ``NewType`` over a union, a bare ``Id`` and a ``Literal`` of a list."""
    return FreshModule(_EDGE_SOURCE)


# --------------------------------------------------------------------------- truth value


def truth_by_if(candidate: object) -> str:
    """``if candidate:`` as user code branches on it; the name of the branch taken."""
    branch = "else"
    if candidate:
        branch = "then"
    return branch


def truth_by_and(first: object, second: object) -> object:
    """``first and second``."""
    return first and second


def truth_by_or(first: object, second: object) -> object:
    """``first or second``."""
    return first or second


def truth_by_not(candidate: object) -> bool:
    """``not candidate``."""
    return not candidate


def chained(low: object, column: object, high: object) -> object:
    """``low < column < high``: Python takes the truth value of ``low < column``."""
    return low < column < high  # type: ignore[operator]


# --------------------------------------------------------------------------- sample predicates

_SAMPLE_PREDICATES: Mapping[str, Callable[[], object]] = types.MappingProxyType(
    {
        "value": lambda: Sheet.count == 1,
        "column": lambda: Sheet.count == Ledger.count,
        "path": lambda: Sheet.total.path(Money.amount) >= Decimal(0),
        "is-null": lambda: Sheet.maybe_count.is_null(),
        "in": lambda: Sheet.name.in_("a", "b"),
    }
)


def sample_predicate(kind: str) -> Any:
    """A fresh predicate of ``kind``, built on demand so a missing operator fails the test that
    uses it, not the module's import."""
    return _SAMPLE_PREDICATES[kind]()
