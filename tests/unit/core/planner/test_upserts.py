"""The rows of read models that a commit writes (#23, ADR-0018)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from platina import Id, UsageError
from platina.core.snapshot.ids import fallback_id
from tests.market.events import OrderNoted
from tests.market.models import Order
from tests.support.commits import key
from tests.support.event_log import MARKET, NOW, greeted, noted, seen
from tests.support.projections import (
    keys_after,
    keys_as,
    paid,
    projection_module,
    rows_of,
    rows_of_two_models,
    the_record,
    upserts,
    written,
)


def test_an_event_without_a_projection_writes_nothing():
    # when / then
    assert upserts(MARKET, seen(1)) == ()


def test_the_events_of_one_row_are_folded_into_one():
    # when
    (statement,) = upserts(MARKET, paid(1, 9, 3), greeted(9), paid(2, 9, 4))
    # then
    assert written(statement) == [
        ("total_amount", "add"),
        ("payments", "add"),
        ("greetings", "add"),
        ("paid_at", "to"),
        ("last", "to"),
    ]
    assert statement.rows == ((key(9), Decimal(7), 2, 1, NOW, "paid", "KRW"),)
    assert statement.projections == (
        "tests.market.spending.user_spending",
        "tests.market.spending.user_greetings",
    )


def test_rows_that_are_written_alike_are_one_statement_in_the_order_of_their_keys():
    # when
    (statement,) = upserts(MARKET, greeted(9), greeted(3), greeted(5))
    # then
    assert statement.rows == (
        (key(3), 1, Decimal(0), "KRW", 0, "nothing"),
        (key(5), 1, Decimal(0), "KRW", 0, "nothing"),
        (key(9), 1, Decimal(0), "KRW", 0, "nothing"),
    )


def test_tables_are_written_in_the_order_of_their_names():
    # when
    texts, notes = upserts(MARKET, noted(1, "first"), noted(2, "first"))
    # then
    assert (texts.entity.table, texts.rows) == ("notes_by_text", (("first", 2),))
    assert (notes.entity.table, notes.rows) == ("order_notes", ((key(1), 1), (key(2), 1)))


def test_one_key_in_two_read_models_is_two_rows():
    # when
    first, second = rows_of_two_models(count=5)
    # then
    assert (first, second) == (("counts", ((key(1), 1),)), ("totals", ((key(1), 5),)))


def test_two_times_that_are_one_moment_are_one_row():
    # given: the hour that New York has twice
    module = projection_module(
        key_line='at: Col[datetime] = pk(generated="projection")',
        key="lambda event: event",
        given=', allow_hot_key="a test"',
    )
    there = datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"), fold=1)
    # when
    found = keys_after(the_record(module), there, there.astimezone(UTC))
    # then
    assert found == (datetime(2026, 11, 1, 6, 30, tzinfo=UTC),)


def test_a_body_without_operations_writes_no_row():
    # when
    (statement,) = upserts(MARKET, noted(1, "second"))
    # then
    assert statement.entity.table == "order_notes"


@pytest.mark.parametrize(
    ("declared", "first", "second"),
    [
        ("int", 2, 10),
        ("str", "B", "a"),
        ("bool", False, True),
        ("date", date(2026, 1, 2), date(2026, 2, 1)),
        ("datetime", NOW, NOW + timedelta(hours=1)),
        ("UUID", UUID(int=2), UUID(int=10)),
        ("Status", "done", "open"),
    ],
)
def test_the_rows_of_a_statement_are_in_the_order_of_their_keys(declared, first, second):
    # given
    module = projection_module(
        key_line=f'key: Col[{declared}] = pk(generated="projection")',
        key="lambda event: None",
        given=', allow_hot_key="a test"',
    )
    low, high = keys_as(module, declared, first, second)
    # when
    found = rows_of(the_record(module).target, [high, low])
    # then
    assert found == (low, high)


def test_the_last_event_of_a_run_wins_where_two_set_one_column():
    # when
    (statement,) = upserts(MARKET, paid(1, 9, 3), paid(2, 9, 4, NOW + timedelta(hours=1)))
    # then
    assert dict(zip(written(statement), statement.rows[0][1:], strict=False))[
        ("paid_at", "to")
    ] == NOW + timedelta(hours=1)


def test_a_test_only_id_never_becomes_a_key():
    # when / then
    with pytest.raises(UsageError, match="a test-only ID reached a commit"):
        upserts(MARKET, OrderNoted(order_id=cast("Id[Order]", fallback_id()), note="x"))
