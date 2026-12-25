"""What ``run_result`` keeps of a returned value (#22): the same value of the same type."""

import enum
import functools
import json
from datetime import UTC, date, time, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from platina import Id, UsageError
from platina.core.engine.stored import restored, stored
from tests.support.commits import key


class Color(enum.StrEnum):
    RED = "red"


storable = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False)
    | st.decimals(allow_nan=False)
    | st.uuids()
    | st.binary()
    | st.datetimes(timezones=st.none() | st.just(UTC)).map(lambda at: at.replace(fold=0))
    | st.dates()
    | st.times().map(lambda at: at.replace(fold=0))
    | st.timedeltas()
    | st.text(st.characters(exclude_categories=["Cs"], exclude_characters="\x00")),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.lists(inner, max_size=3).map(tuple)
        | st.dictionaries(st.text("ab"), inner, max_size=3)
    ),
    max_leaves=8,
)


@given(storable)
def test_a_value_comes_back_equal_and_of_its_type(value):
    # when
    found, created = restored(stored(value, "shop.pay"))
    # then
    assert repr(found) == repr(value)
    assert created == ()


def test_the_form_does_not_change_between_releases():
    # given: what users' databases hold
    value = [None, True, 1, "a", key(1), Decimal("1.50"), (date(2026, 12, 1), time(12)), {"a": 1.5}]
    # when
    text = stored(value, "shop.pay")
    # then
    assert json.loads(text) == {
        "value": [
            "list", None, True, ["int", "1"], "a", ["UUID", str(key(1))], ["Decimal", "1.50"],
            ["tuple", ["date", "2026-12-01"], ["time", "12:00:00"]], ["dict", ["a", ["float", "1.5"]]],
        ],
    }  # fmt: skip


def test_the_created_keys_come_back_as_the_database_added_them():
    # when
    found = restored('{"value":null,"created":[["shop.Tick",[1,2]],["shop.Tick",[3]]]}')
    # then
    assert found == (None, (("shop.Tick", (1, 2)), ("shop.Tick", (3,))))


def test_a_value_too_large_for_its_text_or_nested_too_deep_is_refused():
    # given
    deep = functools.reduce(lambda inner, _: [inner], range(100_000), None)
    # when / then
    with pytest.raises(UsageError, match="too large or nested too deep, which cannot be stored"):
        stored(10**5000, "shop.pay")
    with pytest.raises(UsageError, match="too large or nested too deep, which cannot be stored"):
        stored(deep, "shop.pay")


def test_an_id_comes_back_as_the_uuid_it_is():
    # when / then
    assert restored(stored(Id(str(key(1))), "shop.pay"))[0] == key(1)


@pytest.mark.parametrize(
    "value", [object(), Color.RED, {1}, [print], {"a": timedelta}, "a\x00", "\ud800", {"\x00": 1}]
)
def test_a_value_that_would_not_come_back_is_refused(value):
    # when / then
    with pytest.raises(UsageError, match="cannot be stored for a repeated request"):
        stored(value, "shop.pay")
