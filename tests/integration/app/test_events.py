"""Events in the log, through ``App`` on PostgreSQL (#23, design 4.10, 8.4)."""

from datetime import UTC, datetime, timedelta

import pytest

from platina import NotFound, RetryExhausted, UsageError
from platina.cli import main
from platina.migrate import expire_events
from platina.sql.dialects.postgresql.internal import expire_logged
from tests.market.models import Order, User
from tests.market.paying import cancel
from tests.support.commits import key
from tests.support.database import execute
from tests.support.event_log import (
    aged_events,
    at_once,
    log_columns,
    logged,
    noting,
    paying,
    places_of,
    seeing,
    twice,
)
from tests.support.market import errors

both = pytest.mark.parametrize("variant", ["run", "run_sync"])

NOTED = "tests.market.events.OrderNoted"


@both
def test_an_event_is_stored_with_the_changes_it_came_with(market, variant):
    # when
    result = market.run(variant, paying(21))
    # then
    ((stored),) = logged(market.dsn)
    assert (stored.type, stored.aggregate) == (
        "tests.market.events.OrderPaid",
        "tests.market.models.Order",
    )
    assert (stored.aggregate_id, stored.version, stored.position) == (key(21), 2, 0)
    assert stored.payload["total"] == {"amount": "0", "currency": "KRW"}
    assert market.columns(Order, "id", "version") == [(key(21), 2), (key(22), 1)]
    assert result.events[0].order_id == key(21)


def test_events_without_other_writes_move_the_versions_of_their_roots(market):
    # when
    market.run("run", noting(22))
    market.run("run", noting(22))
    # then
    assert log_columns(market.dsn, "run", "position", "aggregate_id", "version") == [
        (0, 0, key(22), 2),
        (0, 1, key(1), 2),
        (0, 2, key(22), 2),
        (1, 0, key(22), 3),
        (1, 1, key(1), 3),
        (1, 2, key(22), 3),
    ]
    assert market.columns(User, "version") == [(3,)]


def test_an_unordered_event_writes_only_the_log(market):
    # when: no order 99 exists, and nothing asks for it
    market.run("run", seeing(99))
    # then
    assert log_columns(market.dsn, "aggregate_id", "version") == [(key(99), 0)]


def test_an_event_of_a_root_that_does_not_exist_is_refused(market):
    # when
    with pytest.raises(NotFound, match="an aggregate that has no row") as raised:
        market.run("run", noting(99))
    # then
    assert raised.value.usecase == "tests.market.paying.note"
    assert logged(market.dsn) == []
    assert market.columns(User, "version") == [(1,)]


def test_the_event_of_a_deleted_order_outlives_it(market):
    # when
    market.run("run", cancel.bind(order=Order.ref(key(21))))
    # then
    assert log_columns(market.dsn, "type", "version") == [(NOTED, 2)]
    assert market.columns(Order, "id") == [(key(22),)]


def test_runs_that_only_emit_events_of_one_order_are_put_in_order(market):
    # when: all of them write one row, so some may run out of attempts
    ended = market.together([noting(22)] * 12)
    # then: one version per committed run, although all of them ran at once
    committed = len(ended) - len(errors(ended))
    assert committed >= 1
    assert set(errors(ended)) <= {RetryExhausted}
    assert log_columns(market.dsn, "version", of="OrderNoted") == twice(committed)


def test_a_repeated_request_stores_its_events_once(market):
    # given
    bound = paying(21)
    # when
    market.run("run", bound, idempotency_key="once")
    market.run("run", bound, idempotency_key="once")
    # then
    assert len(logged(market.dsn)) == 1


def test_expired_events_go_in_batches_and_later_ones_stay(market):
    # given: more than two batches
    aged_events(market.dsn, 23_000)
    market.run("run", noting(22))
    # when
    removed = expire_events(market.dsn, older_than=timedelta(days=30))
    # then
    assert removed == 23_000
    assert len(logged(market.dsn)) == 3


def test_each_batch_starts_after_the_last_event_of_the_one_before(market):
    # given: three events in a transaction, their numbers from 1
    aged_events(market.dsn, 20_000)
    # when
    places = places_of(market.dsn, expire_logged(datetime.now(UTC) - timedelta(days=30)))
    # then
    assert places == [("0", 0), ("3333", 10_000), ("6666", 20_000)]


def test_an_event_dated_in_the_future_does_not_hold_the_others_back(market):
    # given: it is the first in the order of the key
    aged_events(market.dsn, 23_000)
    execute(
        market.dsn,
        "UPDATE platina_internal.event_log SET stored_at = now() + interval '1 year' "
        "WHERE (xid, seq) = (SELECT xid, seq FROM platina_internal.event_log ORDER BY xid, seq "
        "LIMIT 1)",
    )
    # when
    removed = expire_events(market.dsn, older_than=timedelta(days=30))
    # then
    assert removed == 22_999
    assert len(logged(market.dsn)) == 1


def test_two_cleanups_at_once_remove_every_event_once(market):
    # given
    aged_events(market.dsn, 45_000)
    # when
    removed = at_once(expire_events, market.dsn, older_than=timedelta(days=30))
    # then
    assert sum(removed) == 45_000
    assert logged(market.dsn) == []


def test_a_batch_of_expired_events_does_not_read_the_whole_log(market):
    # given: enough rows that reading them all is the worse plan
    aged_events(market.dsn, 60_000)
    expiry = expire_logged(datetime.now(UTC) - timedelta(days=30))
    _, delete, _ = expiry.batch(expiry.start)
    # when / then
    assert "event_log" not in market.tables_read_whole(delete)


def test_events_are_kept_for_at_least_a_day(market):
    # when / then
    with pytest.raises(UsageError, match="at least a day"):
        expire_events(market.dsn, older_than=timedelta(hours=23))


def test_the_command_says_how_many_events_it_removed(market, capsys):
    # given
    aged_events(market.dsn, 5)
    # when
    status = main(["expire-events", "--dsn", market.dsn, "--days", "30"])
    # then
    assert (status, capsys.readouterr().out) == (0, "removed 5 event(s) older than 30 day(s)\n")
