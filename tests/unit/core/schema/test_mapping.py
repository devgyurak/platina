"""The type mapping of ``platina.core.schema.mapping`` (#9 part E1): one table that the run-time
value check and seal (E2) both read (#9 comment 7283545333, "one table, not two").

``members`` / ``without_none`` read a declared type as the checkers do (``Annotated`` stripped, a
PEP 695 ``type`` alias resolved, unions flattened, a member that appears twice kept once, compared
without hashing so an unhashable ``Literal[[1]]`` is a member like any other); they moved here
from ``platina.core.model.checks``, which no longer re-exports them. A ``type`` alias that refers
to itself has no value class and no column type, and never a ``RecursionError``; it is nullable
only through a real ``None`` (``type Echo = Echo`` and ``type Grows = int | Grows`` are not).
``value_class`` maps a declared type to the class a value is checked against (``None`` when
Phase 1a has no column type for it: a plain class is ``None`` now, the D-era "any other class"
row is gone, and so is an enum without members - ``Enum``, ``IntEnum``, ``StrEnum``, ``Flag``, an
empty subclass - and an enum with a member value that is not a ``str`` - an ``IntEnum``, a plain
``Enum`` with ``int`` values, a mixed one: an enum column stores its members' values as text,
maintainer 2026-12-01). ``no_column_type_hint`` says why such an enum has no column type - with
the values' type as the example (`` `Col[int]` ``) when they share one, none for mixed value
types - and gives the generic hint for any other type. ``accepts`` is D's rule plus an aware
``datetime`` (a naive value would be read in the session ``TimeZone``, maintainer 2026-12-01; a
``tzinfo`` whose ``utcoffset()`` raises - whatever it raises, ``RuntimeError`` included - is not
aware either, and ``accepts`` does not raise), and
``mismatch_hint`` names an aware value by its ``utcoffset()`` for a naive one. An ``IntEnum``
member is an ``int``; a member of a plain ``Enum`` with ``int`` values is not.
``mismatch_message`` says a naive ``datetime`` (or one whose ``tzinfo`` raises) is not aware -
its ``utcoffset()`` is ``None`` or fails - and names the expected and the given type for any
other value. ``column_type`` maps a declared type to a dialect-neutral ``ColumnType`` through
every spelling (``length`` and ``enum_as`` included); nullability is not part of it, ``length``
on a non-``str`` and ``enum_as`` on a non-enum are ignored here (seal rejects them, E2).
"""

import dataclasses
import enum
import typing
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal, NewType
from uuid import UUID

import pytest

from platina.core.schema.mapping import (
    ColumnKind,
    ColumnType,
    accepts,
    class_of,
    column_type,
    members,
    mismatch_hint,
    mismatch_message,
    no_column_type_hint,
    value_class,
    without_none,
)
from platina.core.schema.types import Id
from tests.support.comparisons import (
    Color,
    Hollow,
    Level,
    Rank,
    Score,
    Shade,
    Slot,
    SubSlot,
    Tone,
)
from tests.support.entities import Order
from tests.support.fields import Money, Price
from tests.support.mapping import (
    AWARE_PLUS_NINE,
    AWARE_UTC,
    AWARE_ZONE,
    BROKEN_TZINFOS,
    DAY,
    GENERIC_HINT,
    GHOST_ID,
    KEY,
    MAYBE_INT,
    MIXED_ENUM_HINT,
    NAIVE,
    NESTED_OPTIONAL,
    NO_OFFSET,
    NON_TEXT_ENUM_HINT,
    UNHASHABLE_LITERAL,
    Code,
    Count,
    Mixed,
    recursive_alias,
    with_tzinfo,
)

type Amount = Decimal
type MaybeCount = int | None

# --------------------------------------------------------------------------- members, without_none


@pytest.mark.parametrize(
    ("declared", "expected"),
    [
        (int, (int,)),
        (int | None, (int, type(None))),
        (Annotated[int, 7], (int,)),
        (MaybeCount, (int, type(None))),
        (NESTED_OPTIONAL, (int, str, type(None))),
    ],
    ids=["plain", "union", "annotated", "alias", "nested"],
)
def test_members_strips_annotated_resolves_aliases_and_flattens_unions(declared, expected):
    # when
    found = members(declared)
    # then
    assert found == expected


@pytest.mark.parametrize(
    ("declared", "expected"),
    [
        (int, (int, False)),
        (int | None, (int, True)),
        (MaybeCount, (int, True)),
        (Amount, (Decimal, False)),
    ],
    ids=["plain", "nullable", "nullable-alias", "alias"],
)
def test_without_none_returns_the_one_member_and_nullability(declared, expected):
    # when
    found = without_none(declared)
    # then
    assert found == expected


@pytest.mark.parametrize(
    "declared",
    [int | Annotated[int, "doc"], int | MaybeCount, Annotated[int | None, 7] | MaybeCount],
    ids=["annotated-twice", "alias-twice", "both"],
)
def test_members_keeps_a_member_that_appears_twice_once(declared):
    # when
    found = members(declared)
    # then
    assert found.count(int) == 1


def test_without_none_of_a_member_that_appears_twice_returns_it_and_nullability():
    # when
    found = without_none(int | MaybeCount)
    # then
    assert found == (int, True)


def test_without_none_of_a_union_of_several_members_returns_the_union():
    # when
    found = without_none(int | str | None)
    # then
    assert found == (int | str | None, True)


def test_members_of_an_unhashable_literal_keeps_it_without_hashing():
    # given: Literal[[1]] | None, whose Literal member cannot be hashed
    declared = UNHASHABLE_LITERAL
    # when
    found = members(declared)
    # then
    assert (len(found), found[1]) == (2, type(None))


def test_without_none_of_an_unhashable_literal_is_nullable():
    # when
    _, nullable = without_none(UNHASHABLE_LITERAL)
    # then
    assert nullable is True


@pytest.mark.parametrize("name", ["Grows", "Echo"], ids=["int-or-itself", "only-itself"])
def test_without_none_of_a_recursive_alias_without_none_is_not_nullable(name):
    # given: type Grows = int | Grows; type Echo = Echo
    declared = recursive_alias(name)
    # when
    _, nullable = without_none(declared)
    # then
    assert nullable is False


@pytest.mark.parametrize("name", ["Self", "Ping"], ids=["self", "through-another-alias"])
def test_without_none_of_a_recursive_alias_with_a_real_none_is_nullable(name):
    # given: type Self = Self | None; type Ping = Pong | None, type Pong = Ping | int
    declared = recursive_alias(name)
    # when
    _, nullable = without_none(declared)
    # then
    assert nullable is True


# --------------------------------------------------------------------------- value_class


@pytest.mark.parametrize(
    "declared",
    [int, float, Decimal, bool, str, date, datetime],
    ids=["int", "float", "decimal", "bool", "str", "date", "datetime"],
)
def test_value_class_of_a_scalar_is_itself(declared):
    # when
    cls = value_class(declared)
    # then
    assert cls is declared


@pytest.mark.parametrize(
    "declared",
    [UUID, Id[Order], GHOST_ID, Id],
    ids=["uuid", "id-of-entity", "id-of-forward-ref", "bare-id"],
)
def test_value_class_of_a_key_is_uuid(declared):
    # when
    cls = value_class(declared)
    # then
    assert cls is UUID


@pytest.mark.parametrize("declared", [Color, Tone], ids=["str-enum-values", "str-enum"])
def test_value_class_of_a_str_valued_enum_is_itself(declared):
    # when
    cls = value_class(declared)
    # then
    assert cls is declared


@pytest.mark.parametrize(
    "declared",
    [Level, Rank, Mixed, Level | None],
    ids=["int-enum", "int-values", "mixed-values", "nullable-int-enum"],
)
def test_value_class_of_an_enum_with_a_value_that_is_not_a_str_is_none(declared):
    # when
    cls = value_class(declared)
    # then
    assert cls is None


@pytest.mark.parametrize(
    "declared",
    [int | Annotated[int, "doc"], int | MaybeCount],
    ids=["annotated-twice", "alias-twice"],
)
def test_value_class_of_a_member_that_appears_twice_is_that_member(declared):
    # when
    cls = value_class(declared)
    # then
    assert cls is int


@pytest.mark.parametrize(
    "declared",
    [enum.Enum, enum.IntEnum, enum.StrEnum, enum.Flag, Hollow],
    ids=["enum", "int-enum", "str-enum", "flag", "empty-subclass"],
)
def test_value_class_of_an_enum_without_members_is_none(declared):
    # when
    cls = value_class(declared)
    # then
    assert cls is None


@pytest.mark.parametrize(
    "name",
    ["Self", "Ping", "Grows", "Echo"],
    ids=["self", "through-another-alias", "int-or-itself", "only-itself"],
)
def test_value_class_of_a_recursive_alias_is_none(name):
    # given: type Self = Self | None; type Ping = Pong | None, type Pong = Ping | int;
    # type Grows = int | Grows; type Echo = Echo
    declared = recursive_alias(name)
    # when
    cls = value_class(declared)
    # then
    assert cls is None


def test_value_class_of_a_value_class_is_itself():
    # when
    cls = value_class(Money)
    # then
    assert cls is Money


@pytest.mark.parametrize(
    ("declared", "expected"),
    [
        (int | None, int),
        (Score, int),
        (Annotated[int, 7], int),
        (Amount, Decimal),
        (MaybeCount, int),
        (Id[Order] | None, UUID),
        (NewType("Key", Id[Order]), UUID),
        (Color | None, Color),
    ],
    ids=[
        "nullable",
        "new-type",
        "annotated",
        "alias",
        "nullable-alias",
        "nullable-id",
        "new-type-of-id",
        "nullable-enum",
    ],
)
def test_value_class_reads_through_none_new_type_annotated_and_aliases(declared, expected):
    # when
    cls = value_class(declared)
    # then
    assert cls is expected


@pytest.mark.parametrize(
    "declared",
    [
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
    ],
    ids=[
        "literal",
        "generic-alias",
        "object",
        "any",
        "union",
        "time",
        "timedelta",
        "bytes",
        "plain-class",
        "plain-subclass",
        "str-subclass",
        "int-subclass",
        "entity",
        "new-type-over-union",
        "unhashable-literal",
    ],
)
def test_value_class_of_a_type_without_a_column_type_is_none(declared):
    # when
    cls = value_class(declared)
    # then
    assert cls is None


# --------------------------------------------------------------------------- accepts


@pytest.mark.parametrize("cls", [int, float, Decimal], ids=["int", "float", "decimal"])
@pytest.mark.parametrize("flag", [True, False])
def test_accepts_rejects_a_bool_for_a_number(cls, flag):
    # when
    accepted = accepts(cls, flag)
    # then
    assert not accepted


def test_accepts_an_int_for_a_float():
    # when
    accepted = accepts(float, 1)
    # then
    assert accepted


@pytest.mark.parametrize(
    ("cls", "value"),
    [(int, 1.0), (int, Decimal(1)), (Decimal, 1), (Decimal, 1.0), (bool, 1)],
    ids=["float-on-int", "decimal-on-int", "int-on-decimal", "float-on-decimal", "int-on-bool"],
)
def test_accepts_promotes_no_other_number(cls, value):
    # when
    accepted = accepts(cls, value)
    # then
    assert not accepted


def test_accepts_an_int_enum_member_for_an_int():
    # when
    accepted = accepts(int, Level.LOW)
    # then
    assert accepted


def test_accepts_rejects_a_member_of_an_enum_with_int_values_for_an_int():
    # when
    accepted = accepts(int, Rank.FIRST)
    # then
    assert not accepted


def test_accepts_a_str_enum_member_for_a_str():
    # when
    accepted = accepts(str, Tone.SOFT)
    # then
    assert accepted


def test_accepts_a_date_for_a_date():
    # when
    accepted = accepts(date, DAY)
    # then
    assert accepted


@pytest.mark.parametrize("value", [NAIVE, AWARE_UTC], ids=["naive", "aware"])
def test_accepts_rejects_a_datetime_for_a_date(value):
    # when
    accepted = accepts(date, value)
    # then
    assert not accepted


@pytest.mark.parametrize(
    "value",
    [AWARE_UTC, AWARE_PLUS_NINE, AWARE_ZONE],
    ids=["utc", "plus-nine", "zoneinfo"],
)
def test_accepts_an_aware_datetime_for_a_datetime(value):
    # when
    accepted = accepts(datetime, value)
    # then
    assert accepted


@pytest.mark.parametrize("value", [NAIVE, NO_OFFSET], ids=["no-tzinfo", "tzinfo-without-offset"])
def test_accepts_rejects_a_naive_datetime_for_a_datetime(value):
    # when
    accepted = accepts(datetime, value)
    # then
    assert not accepted


@pytest.mark.parametrize(
    "zone",
    BROKEN_TZINFOS,
    ids=[
        "not-implemented",
        "raises-type-error",
        "out-of-range",
        "not-a-timedelta",
        "raises-runtime-error",
    ],
)
def test_accepts_rejects_a_datetime_whose_tzinfo_breaks_utcoffset_without_raising(zone):
    # given
    value = with_tzinfo(zone)
    # when
    accepted = accepts(datetime, value)
    # then
    assert not accepted


EAST = timezone(timedelta(hours=14))
WEST = timezone(timedelta(hours=-8))


@pytest.mark.parametrize(
    ("cls", "value", "message"),
    [
        (datetime, datetime(9999, 12, 31, 20, tzinfo=WEST), "from year 1 to year 9999 in UTC"),
        (datetime, datetime(1, 1, 1, tzinfo=EAST), "from year 1 to year 9999 in UTC"),
        (float, 10**400, "not an int beyond its range"),
        (str, "a\x00b", "NUL character"),
        (str, "\udc80", "lone surrogate"),
    ],
)
def test_a_value_that_the_database_cannot_give_back_is_refused(cls, value, message):
    # when
    accepted = accepts(cls, value)
    # then
    assert not accepted
    assert message in mismatch_message(cls, value)
    assert f"type {cls.__name__}" not in mismatch_hint(cls, value)


@pytest.mark.parametrize(
    ("cls", "value"),
    [
        (datetime, datetime(9999, 12, 31, 23, tzinfo=EAST)),
        (datetime, datetime(1, 1, 1, tzinfo=WEST)),
        (float, 10**300),
        (str, "한글 😀"),
    ],
)
def test_a_value_near_the_limits_is_accepted(cls, value):
    # when
    accepted = accepts(cls, value)
    # then
    assert accepted


def test_accepts_rejects_a_date_for_a_datetime():
    # when
    accepted = accepts(datetime, DAY)
    # then
    assert not accepted


@pytest.mark.parametrize(
    ("cls", "value", "expected"),
    [
        (Color, Color.RED, True),
        (Color, "red", False),
        (Color, Shade.RED, False),
        (Tone, "soft", False),
    ],
    ids=["member", "raw-value", "other-enum-member", "raw-str"],
)
def test_accepts_only_a_member_for_an_enum(cls, value, expected):
    # when
    accepted = accepts(cls, value)
    # then
    assert accepted is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(KEY, True), (str(KEY), False), (KEY.int, False)],
    ids=["uuid", "str", "int"],
)
def test_accepts_only_a_uuid_for_a_uuid(value, expected):
    # when
    accepted = accepts(UUID, value)
    # then
    assert accepted is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(Money(amount=Decimal(1)), True), (Price(amount=Decimal(1)), False)],
    ids=["same-value-class", "other-value-class"],
)
def test_accepts_only_an_instance_for_a_value_class(value, expected):
    # when
    accepted = accepts(Money, value)
    # then
    assert accepted is expected


# --------------------------------------------------------------------------- mismatch_hint


def test_mismatch_hint_of_a_bool_for_a_number_says_a_bool_is_not_a_number():
    # when
    hint = mismatch_hint(int, True)
    # then
    assert "a bool is not a number" in hint


def test_mismatch_hint_of_a_datetime_for_a_date_says_to_pass_its_date():
    # when
    hint = mismatch_hint(date, AWARE_UTC)
    # then
    assert "value.date()" in hint


@pytest.mark.parametrize("value", [NAIVE, NO_OFFSET], ids=["no-tzinfo", "tzinfo-without-offset"])
def test_mismatch_hint_of_a_naive_datetime_names_an_aware_value(value):
    # when
    hint = mismatch_hint(datetime, value)
    # then
    assert "aware" in hint


@pytest.mark.parametrize("value", [NAIVE, NO_OFFSET], ids=["no-tzinfo", "tzinfo-without-offset"])
def test_mismatch_hint_of_a_naive_datetime_names_utcoffset(value):
    # when
    hint = mismatch_hint(datetime, value)
    # then
    assert "utcoffset()" in hint


def test_mismatch_hint_of_another_value_names_the_type_to_pass():
    # when
    hint = mismatch_hint(int, "1")
    # then
    assert "pass a value of type int" in hint


# --------------------------------------------------------------------------- mismatch_message


@pytest.mark.parametrize("value", [NAIVE, NO_OFFSET], ids=["no-tzinfo", "tzinfo-without-offset"])
def test_mismatch_message_of_a_naive_datetime_says_an_aware_one_is_taken(value):
    # when
    message = mismatch_message(datetime, value)
    # then
    assert message == (
        "takes an aware datetime, not a naive one (its utcoffset() is None or fails)"
    )


@pytest.mark.parametrize(
    "zone",
    BROKEN_TZINFOS,
    ids=[
        "not-implemented",
        "raises-type-error",
        "out-of-range",
        "not-a-timedelta",
        "raises-runtime-error",
    ],
)
def test_mismatch_message_of_a_datetime_whose_tzinfo_breaks_utcoffset_says_an_aware_one_is_taken(
    zone,
):
    # given
    value = with_tzinfo(zone)
    # when
    message = mismatch_message(datetime, value)
    # then
    assert message == (
        "takes an aware datetime, not a naive one (its utcoffset() is None or fails)"
    )


@pytest.mark.parametrize(
    ("cls", "value", "expected"),
    [
        (date, AWARE_UTC, "takes a value of type date, not datetime"),
        (int, "1", "takes a value of type int, not str"),
        (datetime, DAY, "takes a value of type datetime, not date"),
    ],
    ids=["datetime-on-date", "str-on-int", "date-on-datetime"],
)
def test_mismatch_message_of_another_value_names_the_expected_and_the_given_type(
    cls, value, expected
):
    # when
    message = mismatch_message(cls, value)
    # then
    assert message == expected


# --------------------------------------------------------------------------- no_column_type_hint


@pytest.mark.parametrize(
    "declared",
    [Level, Rank, Level | None, Annotated[Rank, "meta"]],
    ids=["int-enum", "int-values", "nullable-int-enum", "annotated-int-values"],
)
def test_no_column_type_hint_of_an_enum_with_a_value_that_is_not_a_str_says_to_use_a_str_enum(
    declared,
):
    # when
    hint = no_column_type_hint(declared)
    # then
    assert hint == NON_TEXT_ENUM_HINT


def test_no_column_type_hint_of_an_int_enum_gives_col_int_as_the_example():
    # when
    hint = no_column_type_hint(Level)
    # then
    assert "`Col[int]`" in hint


@pytest.mark.parametrize("declared", [Mixed, Mixed | None], ids=["mixed", "nullable-mixed"])
def test_no_column_type_hint_of_an_enum_of_mixed_value_types_gives_no_example(declared):
    # when
    hint = no_column_type_hint(declared)
    # then
    assert (hint, "`Col[" in hint) == (MIXED_ENUM_HINT, False)


@pytest.mark.parametrize(
    "declared",
    [time, timedelta, Literal["a"], int | str, Slot, enum.IntEnum, Hollow],
    ids=["time", "timedelta", "literal", "union", "plain-class", "int-enum-base", "empty-enum"],
)
def test_no_column_type_hint_of_another_type_says_to_declare_a_column_type(declared):
    # when
    hint = no_column_type_hint(declared)
    # then
    assert hint == GENERIC_HINT


# --------------------------------------------------------------------------- ColumnType


def test_column_kind_lists_the_dialect_neutral_kinds():
    # when
    kinds = typing.get_args(ColumnKind.__value__)
    # then
    assert set(kinds) == {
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
    }


def test_column_type_defaults_to_no_length_and_no_enum():
    # when
    built = ColumnType("text")
    # then
    assert (built.kind, built.length, built.enum) == ("text", None, None)


def test_column_type_is_a_frozen_dataclass():
    # given
    built = ColumnType("text")
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        built.kind = "varchar"  # type: ignore[misc]


def test_column_type_is_slotted():
    # when
    slots = ColumnType.__slots__
    # then
    assert set(slots) == {"kind", "length", "enum"}


def test_column_type_equality_is_by_value():
    # when
    equal = ColumnType("varchar", length=20) == ColumnType("varchar", length=20)
    # then
    assert equal


# --------------------------------------------------------------------------- column_type


@pytest.mark.parametrize(
    ("declared", "expected"),
    [
        (int, ColumnType("bigint")),
        (float, ColumnType("double")),
        (Decimal, ColumnType("numeric")),
        (bool, ColumnType("boolean")),
        (str, ColumnType("text")),
        (date, ColumnType("date")),
        (datetime, ColumnType("timestamptz")),
        (UUID, ColumnType("uuid")),
        (Id[Order], ColumnType("uuid")),
        (GHOST_ID, ColumnType("uuid")),
        (Id, ColumnType("uuid")),
    ],
    ids=[
        "int",
        "float",
        "decimal",
        "bool",
        "str",
        "date",
        "datetime",
        "uuid",
        "id-of-entity",
        "id-of-forward-ref",
        "bare-id",
    ],
)
def test_column_type_of_a_scalar_or_key(declared, expected):
    # when
    found = column_type(declared)
    # then
    assert found == expected


@pytest.mark.parametrize(
    "declared", [int, float, Decimal, bool, str, date, datetime, UUID, Id[Order], Color]
)
def test_the_class_of_a_column_is_the_one_its_operators_check(declared):
    # given
    column = column_type(declared)
    assert column is not None
    # when / then
    assert class_of(column) is value_class(declared)


def test_the_class_of_a_varchar_is_str():
    # when / then
    assert class_of(ColumnType("varchar", length=5)) is str


def test_column_type_of_a_str_with_a_length_is_varchar_of_that_length():
    # when
    found = column_type(str, length=20)
    # then
    assert found == ColumnType("varchar", length=20)


@pytest.mark.parametrize(
    ("declared", "nullable"),
    [(int, int | None), (str, str | None), (Id[Order], Id[Order] | None), (Color, Color | None)],
    ids=["int", "str", "id", "enum"],
)
def test_column_type_ignores_nullability(declared, nullable):
    # when
    found = column_type(nullable)
    # then
    assert found == column_type(declared)


@pytest.mark.parametrize(
    ("declared", "expected"),
    [(Score, ColumnType("bigint")), (Annotated[str, 7], ColumnType("text"))],
    ids=["new-type", "annotated"],
)
def test_column_type_reads_through_new_type_and_annotated(declared, expected):
    # when
    found = column_type(declared)
    # then
    assert found == expected


@pytest.mark.parametrize(
    "declared",
    [str | None, Annotated[str, "name"], NewType("Name", str)],
    ids=["nullable", "annotated", "new-type"],
)
def test_column_type_of_a_spelling_of_str_with_a_length_is_varchar_of_that_length(declared):
    # when
    found = column_type(declared, length=20)
    # then
    assert found == ColumnType("varchar", length=20)


def test_column_type_of_a_nullable_str_valued_enum_stored_native_is_enum_native():
    # when
    found = column_type(Tone | None, enum_as="native")
    # then
    assert found == ColumnType("enum_native", enum=Tone)


@pytest.mark.parametrize("enum_as", [None, "text"], ids=["default", "text"])
@pytest.mark.parametrize("enum", [Color, Tone], ids=["enum-of-strs", "str-enum"])
def test_column_type_of_a_str_valued_enum_is_enum_text(enum, enum_as):
    # when
    found = column_type(enum, enum_as=enum_as)
    # then
    assert found == ColumnType("enum_text", enum=enum)


@pytest.mark.parametrize("enum", [Color, Tone], ids=["enum-of-strs", "str-enum"])
def test_column_type_of_a_str_valued_enum_stored_native_is_enum_native(enum):
    # when
    found = column_type(enum, enum_as="native")
    # then
    assert found == ColumnType("enum_native", enum=enum)


@pytest.mark.parametrize("enum_as", [None, "text", "native"], ids=["default", "text", "native"])
@pytest.mark.parametrize("enum", [Level, Rank, Mixed], ids=["int-enum", "int-values", "mixed"])
def test_column_type_of_an_enum_with_a_value_that_is_not_a_str_is_none(enum, enum_as):
    # when
    found = column_type(enum, enum_as=enum_as)
    # then
    assert found is None


def test_column_type_of_a_value_class_is_none():
    # when
    found = column_type(Money)
    # then
    assert found is None


@pytest.mark.parametrize(
    "declared",
    [
        Literal["a"],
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
    ],
    ids=[
        "literal",
        "generic-alias",
        "object",
        "any",
        "union",
        "time",
        "timedelta",
        "bytes",
        "plain-class",
        "plain-subclass",
        "str-subclass",
        "int-subclass",
        "entity",
        "new-type-over-union",
        "unhashable-literal",
    ],
)
def test_column_type_of_a_type_without_a_value_class_is_none(declared):
    # when
    found = column_type(declared)
    # then
    assert found is None


@pytest.mark.parametrize("enum_as", [None, "text", "native"], ids=["default", "text", "native"])
@pytest.mark.parametrize(
    "declared",
    [enum.Enum, enum.IntEnum, enum.StrEnum, enum.Flag, Hollow],
    ids=["enum", "int-enum", "str-enum", "flag", "empty-subclass"],
)
def test_column_type_of_an_enum_without_members_is_none(declared, enum_as):
    # when
    found = column_type(declared, enum_as=enum_as)
    # then
    assert found is None


@pytest.mark.parametrize(
    "name",
    ["Self", "Ping", "Grows", "Echo"],
    ids=["self", "through-another-alias", "int-or-itself", "only-itself"],
)
def test_column_type_of_a_recursive_alias_is_none(name):
    # given: type Self = Self | None; type Ping = Pong | None, type Pong = Ping | int;
    # type Grows = int | Grows; type Echo = Echo
    declared = recursive_alias(name)
    # when
    found = column_type(declared)
    # then
    assert found is None


@pytest.mark.parametrize(
    ("declared", "expected"),
    [(int, ColumnType("bigint")), (Color, ColumnType("enum_text", enum=Color))],
    ids=["int", "enum"],
)
def test_column_type_ignores_a_length_on_a_type_that_is_not_str(declared, expected):
    # when
    found = column_type(declared, length=20)
    # then
    assert found == expected


@pytest.mark.parametrize(
    ("declared", "expected"),
    [(int, ColumnType("bigint")), (str, ColumnType("text"))],
    ids=["int", "str"],
)
def test_column_type_ignores_enum_as_on_a_type_that_is_not_an_enum(declared, expected):
    # when
    found = column_type(declared, enum_as="native")
    # then
    assert found == expected
