"""The rows a commit appends to the event log (#23, design 8.4)."""

from decimal import Decimal

from platina import emit, insert
from platina.core.changes.record import Record
from platina.core.planner.events import plan_events
from tests.market.events import OrderNoted, OrderSeen
from tests.market.models import Money, Order
from tests.support.commits import key, new
from tests.support.event_log import (
    ENTITIES,
    appended,
    bumped,
    event_types,
    greeted,
    noted,
    order,
    seen,
    versions,
)


def test_without_an_event_there_is_no_statement():
    # when / then
    assert plan_events(Record(), ENTITIES) == ()


def test_an_event_has_the_version_that_its_written_root_gets():
    # given
    loaded, made = order(1, version=7), new(lambda: Order(total=Money(amount=Decimal(1))), 2)
    # when
    statement = appended(
        emit(noted(1)), emit(noted(2)), loaded.set(Order.user_id.to(None)), insert(made)
    )
    # then
    assert (versions(statement), statement.bumps) == ([8, 1], ())


def test_the_last_event_of_a_deleted_root_comes_after_the_others():
    # when
    statement = appended(order(1, version=7).delete(), emit(noted(1)))
    # then
    assert (versions(statement), statement.bumps) == ([8], ())


def test_a_root_that_only_has_events_is_written_once():
    # when
    statement = appended(emit(noted(1)), emit(greeted(3)), emit(noted(2)), emit(noted(1)))
    # then
    assert versions(statement) == [None] * 4
    assert bumped(statement) == [
        ("orders", (key(1), key(2))),
        ("users", (key(3),)),
    ]


def test_an_unordered_event_leaves_its_root_alone():
    # when
    statement = appended(emit(seen(1)), order(1).set(Order.user_id.to(None)))
    # then
    assert (versions(statement), statement.bumps) == ([0], ())


def test_events_keep_the_order_they_were_emitted_in():
    # when
    statement = appended(emit(noted(2)), emit(seen(1)), emit(noted(1)))
    # then
    assert event_types(statement) == [OrderNoted, OrderSeen, OrderNoted]
