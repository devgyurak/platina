"""An event as JSON and back (#23, ADR-0018)."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from hypothesis import given

from platina import UsageError
from platina.core.planner.payload import event_of, payload_of
from platina.core.snapshot.ids import fallback_id
from tests.market.events import Measured
from tests.support.event_log import measured, measurements, payload, round_trip
from tests.support.projections import SIZED, projection_module, sealed_event


def test_a_payload_is_plain_json_with_a_member_per_field():
    # when / then
    assert payload(measured(maybe=7)) == {
        "order_id": "00000000-0001-7000-8000-000000000001",
        "trace": "00000000-0000-0000-0000-000000000005",
        "count": 2**60,
        "ratio": 0.1,
        "exact": "10.50",
        "text": '한 "줄"',
        "yes": True,
        "day": "2026-12-25",
        "at": "2026-12-25T10:30:00+00:00",
        "status": "paid",
        "price": {"amount": "1.0", "currency": "EUR"},
        "maybe": 7,
    }


@given(event=measurements())
def test_an_event_comes_back_equal(event: Measured):
    # when
    found = round_trip(event)
    # then
    assert found == event


def test_a_decimal_keeps_its_digits_and_a_time_is_stored_in_utc():
    # given
    seoul = datetime(2026, 12, 25, 9, 0, tzinfo=timezone(timedelta(hours=9)))
    # when
    found = payload(measured(exact=Decimal("1.500"), at=seoul))
    # then
    assert (found["exact"], found["at"]) == ("1.500", "2026-12-25T00:00:00+00:00")


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_a_number_json_does_not_have_is_text(value):
    # when
    found = payload(measured(ratio=value))
    # then
    assert found["ratio"] == repr(value)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        pytest.param("at", datetime(2026, 12, 25), "aware datetime", id="a naive time"),
        pytest.param("count", "2", "of type int, not str", id="text for a number"),
        pytest.param("count", None, "of type int, not NoneType", id="None"),
        pytest.param("maybe", 1.5, "of type int, not float", id="a wrong type beside None"),
        pytest.param("text", "a\x00b", "PostgreSQL cannot store", id="NUL"),
        pytest.param("text", "\ud800", "PostgreSQL cannot store", id="half a surrogate pair"),
        pytest.param("trace", fallback_id(), "a test-only ID", id="an ID made outside a run"),
    ],
)
def test_a_value_that_cannot_be_stored_names_its_field(field, value, message):
    # when
    with pytest.raises(UsageError, match=message) as raised:
        payload(measured(**{field: value}))
    # then
    assert (raised.value.entity, raised.value.field) == (Measured, field)


@pytest.mark.parametrize("options", SIZED)
def test_a_value_whose_columns_have_options_is_stored_like_any_other(options):
    # given
    module = projection_module(sized=options)
    event = module.Priced(order_id=UUID(int=1), size=module.Size(amount=Decimal("1.50"), unit="kg"))
    info = sealed_event(module, module.Priced)
    # when
    text = payload_of(info, event)
    # then
    assert '"unit":"kg"' in text
    assert event_of(info, text) == event
