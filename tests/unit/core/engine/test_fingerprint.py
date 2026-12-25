"""The fingerprint of a call with an idempotency key (#22, #58): equal arguments, equal bytes."""

import enum
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from platina import (
    Col,
    Entity,
    Finder,
    Id,
    Repository,
    UsageError,
    column,
    pk,
    value,
    version_column,
)
from platina.core.engine.fingerprint import fingerprint
from tests.support.commits import key


class Color(enum.StrEnum):
    RED = "red"


class Size(enum.Enum):
    RED = "red"
    CRIMSON = "RED"


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


@value
class Points:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


@dataclass(frozen=True)
class Line:
    count: int
    price: Money | None = None


@dataclass(frozen=True)
class Row:
    count: int
    price: Money | None = None


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    number: Col[int] = column(unique=True)
    code: Col[int] = column(unique=True)
    version: Col[int] = version_column()


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()


class Shop(Repository[Order]):
    by_number = Finder(Order.number)
    by_code = Finder(Order.code)


SEOUL = timezone(timedelta(hours=9))
NOON = datetime(2026, 12, 1, 12, tzinfo=UTC)


def of(argument):
    return fingerprint("shop.pay", {"x": argument})


@pytest.mark.parametrize(
    ("one", "same"),
    [
        (Decimal("1.0"), Decimal("1.00")),
        (Decimal(100), Decimal("1E+2")),
        (Decimal("0.00"), Decimal("-0")),
        (0.0, -0.0),
        (time(12, tzinfo=UTC), time(21, tzinfo=SEOUL)),
        (time(20, tzinfo=UTC), time(20, tzinfo=UTC)),
        (NOON, NOON.astimezone(SEOUL)),
        ({"b", "a", "c"}, {"c", "b", "a"}),
        ({"a": 1, "b": 2}, {"b": 2, "a": 1}),
        ([1, 2], (1, 2)),
        ({1, 2}, frozenset({2, 1})),
        (Order.ref(key(1)), Order.ref(key(1))),
        (Line(1, Money(amount=Decimal(3))), Line(1, Money(amount=Decimal("3.0")))),
    ],
)
def test_equal_arguments_have_one_fingerprint(one, same):
    # when / then
    assert of(one) == of(same)


def test_different_arguments_have_different_fingerprints():
    # given
    different = [
        None, "None", "", 0, 1, "1", 1.5, True, "True", Decimal(1), Decimal("0.1"), Decimal(-1),
        Decimal(10), Decimal("NaN"), b"1", b"", NOON, NOON.replace(tzinfo=None), NOON.isoformat(),
        date(2026, 12, 1), time(12), time(12, tzinfo=UTC), time(12, tzinfo=SEOUL), time(12, 0, 0, 1),
        1.0, 1.25, float("inf"), timedelta(1), timedelta(microseconds=1), timedelta(0),
        key(1), str(key(1)), Color.RED, Size.RED, Size.CRIMSON, "red", [], [[]], [1, 2], [2, 1], [[1], 2],
        {1, 2}, {}, {"a": 1}, {"a": 2}, [["a", 1]],
        Money(amount=Decimal(1)), Points(amount=Decimal(1)), Money(amount=Decimal(1), currency="USD"), Line(1), Line(2), Row(1), Row(2),
        Shop().by_number(1), Shop().by_code(1), Shop().by_number(2),
        Order.ref(key(1)), Order.ref(key(2)), Item.ref(key(1)),
        Order.ref(key(1), expected_version=1), Order.ref(key(1), expected_version=2),
    ]  # fmt: skip
    # when / then
    assert len(set(map(of, different))) == len(different)


def test_a_moment_without_a_zone_is_not_taken_for_one_of_the_local_zone():
    # when / then
    assert of(NOON) != of(NOON.astimezone().replace(tzinfo=None))


def test_the_use_case_and_the_parameter_are_part_of_it():
    # when
    prints = {
        fingerprint("shop.pay", {"x": 1, "y": 2}),
        fingerprint("shop.pay", {"x": 2, "y": 1}),
        fingerprint("shop.pay", {"x": 1}),
        fingerprint("shop.refund", {"x": 1, "y": 2}),
    }
    # then
    assert len(prints) == 4
    assert fingerprint("shop.pay", {"y": 2, "x": 1}) in prints


def test_it_does_not_change_between_releases_and_processes():
    # given: the bytes stored in users' databases
    program = (
        "from platina.core.engine.fingerprint import fingerprint\n"
        "print(fingerprint('shop.pay', {'x': [{'b', 'a'}, None, 1]}).hex())"
    )
    # when
    printed = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, check=True
    ).stdout
    # then
    assert printed.strip() == "01de74093bd6a7b0ed4e977d33d8c864e2c17aa8c3c639bbd0361a91a47a7ef03f"


@pytest.mark.parametrize("argument", [object(), [object()], {"a": print}, {"line": Line}, Order])
def test_an_object_without_a_canonical_form_is_named(argument):
    # when / then
    with pytest.raises(UsageError, match="the argument x holds a "):
        of(argument)


plain = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text() | st.decimals(allow_nan=False)
    | st.uuids() | st.binary(),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(), inner, max_size=3),
    max_leaves=8,
)  # fmt: skip


@given(
    st.decimals(allow_nan=False, allow_infinity=False),
    st.decimals(allow_nan=False, allow_infinity=False),
)
def test_two_decimals_share_a_fingerprint_exactly_when_they_are_equal(one, other):
    # when / then
    assert (of(one) == of(other)) == (one == other)


@given(plain)
def test_a_fingerprint_has_33_bytes_and_depends_on_the_value_only(argument):
    # when
    found = of(argument)
    # then
    assert len(found) == 33
    assert found == of(argument)
