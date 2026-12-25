"""Async projections through ``App`` on PostgreSQL (#31, design 4.10, 8.4, ADR-0020)."""

from datetime import timedelta
from decimal import Decimal

import pytest

from platina import ConsumerStopped, DatabaseError, RunTimeout
from platina.migrate import consumers, expire_events, forget_consumer, skip_events
from tests.market.watching import DailyPayments, OrderViews
from tests.support.commits import key
from tests.support.consuming import (
    DAILY,
    VIEWS,
    BrokenWatcher,
    Watcher,
    caught_up,
    emit_in,
    forgotten_between,
    last_event,
    open_transaction,
    place_of,
    put_at,
    worker,
)
from tests.support.event_log import aged_events, paying, seeing
from tests.support.internal import role
from tests.support.real_runs import until_all_is_visible

both = pytest.mark.parametrize("variant", ["catch_up", "catch_up_sync"])
SEEN = ("order_id", "views")


@both
def test_every_committed_event_is_applied_once(market, variant):
    # given
    market.together([seeing(21), seeing(22), seeing(21), paying(21)])
    before = market.rows(OrderViews)
    # when
    caught_up(market, variant)
    caught_up(market, variant)
    # then
    assert before == {}
    assert market.columns(OrderViews, *SEEN) == [(key(21), 2), (key(22), 1)]
    assert market.columns(DailyPayments, "payments", "total_amount") == [(1, Decimal(0))]
    assert place_of(market, VIEWS) == place_of(market, DAILY) == last_event(market)


def test_the_worker_applies_what_runs_emit_meanwhile(market):
    # given
    watcher = Watcher()
    # when
    with worker(market.watched_by(watcher).app, watcher) as working:
        market.together([seeing(21)] * 10)
        market.together([seeing(21)] * 10)
        working.until_applied(VIEWS, 20)
    # then
    assert market.columns(OrderViews, *SEEN) == [(key(21), 20)]
    assert working.error is None


def test_two_workers_apply_no_event_twice(market):
    # given
    first, second = Watcher(), Watcher()
    # when
    with (
        worker(market.watched_by(first).app, first, poll="1ms"),
        worker(market.watched_by(second).app, second, poll="1ms"),
    ):
        market.together([seeing(21)] * 30)
        market.together([seeing(21)] * 30)
        caught_up(market, "catch_up_sync")
    # then
    assert market.columns(OrderViews, *SEEN) == [(key(21), 60)]


def test_an_event_waits_for_the_transactions_that_began_before_its_own(market):
    # given
    watcher = Watcher()
    watched = market.watched_by(watcher)
    # when
    with open_transaction(market):
        market.run("run", seeing(21))
        with pytest.raises(RunTimeout, match="a transaction that began before one is open"):
            caught_up(watched, "catch_up", timeout="200ms")
        meanwhile = market.rows(OrderViews)
    caught_up(watched, "catch_up")
    # then
    assert meanwhile == {}
    assert watcher.of(VIEWS)[-1].held is None
    assert watcher.longest_held() > timedelta(0)
    assert market.columns(OrderViews, *SEEN) == [(key(21), 1)]


@both
def test_a_consumer_stops_at_an_event_it_cannot_read_and_goes_on_there(market, variant):
    # given
    market.run("run", seeing(21))
    market.run("run", seeing(22))
    market.run("run", seeing(21))
    market.execute(
        "UPDATE platina_internal.event_log SET payload = '{}' "
        "WHERE seq = (SELECT max(seq) - 1 FROM platina_internal.event_log)"
    )
    # when
    with pytest.raises(ConsumerStopped, match="does not go past it") as raised:
        caught_up(market, variant)
    stopped = market.columns(OrderViews, *SEEN)
    market.execute(
        "UPDATE platina_internal.event_log SET payload = jsonb_build_object('order_id', "
        "aggregate_id)"
    )
    caught_up(market, variant)
    # then
    assert isinstance(raised.value.__cause__, (KeyError, TypeError))
    assert stopped == [(key(21), 1)]
    assert market.columns(OrderViews, *SEEN) == [(key(21), 2), (key(22), 1)]


def test_a_consumer_stops_at_the_event_whose_row_the_database_refuses(market):
    # given
    market.execute(
        "INSERT INTO order_views (order_id, views) SELECT id, 9223372036854775806 "
        "FROM orders ORDER BY id LIMIT 1"
    )
    market.one_after_another([seeing(22), seeing(21), seeing(21), seeing(22)])
    # when
    with pytest.raises(ConsumerStopped) as raised:
        caught_up(market, "catch_up")
    # then
    assert isinstance(raised.value.__cause__, DatabaseError)
    assert raised.value.__cause__.sqlstate == "22003"
    assert market.columns(OrderViews, *SEEN) == [(key(21), 2**63 - 1), (key(22), 1)]


def test_the_worker_goes_on_with_the_others_when_one_stops(market, caplog):
    # given
    watcher = Watcher()
    market.run("run", seeing(21))
    market.execute("UPDATE platina_internal.event_log SET payload = '{}'")
    # when
    with worker(market.watched_by(watcher).app, watcher) as working:
        working.until_ended(VIEWS, "stopped")
        market.run("run", paying(21))
        working.until_applied(DAILY, 1)
    # then
    assert (working.error, watcher.events(VIEWS)) == (None, 0)
    assert "it cannot apply an event, and does not go past it" in caplog.text


def test_an_observer_that_fails_changes_nothing(market, caplog):
    # given
    market.run("run", seeing(21))
    # when
    caught_up(market.watched_by(BrokenWatcher()), "catch_up")
    # then
    assert market.columns(OrderViews, *SEEN) == [(key(21), 1)]
    assert "the observer" in caplog.text


def test_the_worker_survives_the_loss_of_its_connections(market):
    # given
    watcher = Watcher()
    market.run("run", seeing(21))
    # when
    with worker(market.watched_by(watcher).app, watcher) as working:
        working.until_applied(VIEWS, 1)
        market.cut_connections()
        market.run("run", seeing(21))
        working.until_applied(VIEWS, 2)
    # then
    assert working.error is None
    assert market.columns(OrderViews, *SEEN) == [(key(21), 2)]


def test_the_granted_role_can_consume(market):
    # given
    market.run("run", seeing(21))
    # when
    with role(market.dsn) as (name, dsn):
        market.grant(name)
        caught_up(market.connected_as(dsn), "catch_up")
    # then
    assert market.columns(OrderViews, *SEEN) == [(key(21), 1)]


# --------------------------------------------------------------------------- places


def test_the_cleanup_keeps_what_a_consumer_has_not_applied(market):
    # given
    market.run("run", seeing(21))
    caught_up(market, "catch_up")
    market.run("run", seeing(21))
    market.execute("UPDATE platina_internal.event_log SET stored_at = now() - interval '40 days'")
    # when
    kept = expire_events(market.dsn, older_than=timedelta(days=30))
    caught_up(market, "catch_up")
    rest = expire_events(market.dsn, older_than=timedelta(days=30))
    # then
    assert (kept, rest) == (1, 1)
    assert market.columns(OrderViews, *SEEN) == [(key(21), 2)]


def test_the_cleanup_stops_at_the_slowest_consumer(market):
    # given: one consumer is an event behind, as one that stopped
    market.run("run", seeing(21))
    caught_up(market, "catch_up")
    behind = place_of(market, VIEWS)
    market.run("run", seeing(22))
    caught_up(market, "catch_up")
    put_at(market, VIEWS, behind)
    market.execute("UPDATE platina_internal.event_log SET stored_at = now() - interval '40 days'")
    # when
    removed = expire_events(market.dsn, older_than=timedelta(days=30))
    caught_up(market, "catch_up")
    # then
    assert removed == 1
    assert market.columns(OrderViews, *SEEN) == [(key(21), 1), (key(22), 2)]


def test_a_consumer_that_is_forgotten_during_a_pass_is_not_put_behind_its_events(market):
    # given
    market.run("run", seeing(21))
    caught_up(market, "catch_up")
    market.run("run", seeing(21))
    # when
    ended = forgotten_between(market, VIEWS)
    # then
    assert ended.outcome == "moved"
    assert place_of(market, VIEWS) is None
    assert market.columns(OrderViews, *SEEN) == [(key(21), 1)]


def test_the_places_say_what_is_left(market):
    # given
    market.run("run", seeing(21))
    caught_up(market, "catch_up")
    market.run("run", seeing(21))
    # when
    daily, views = consumers(market.dsn)
    # then
    assert (daily.name, daily.waiting) == (DAILY, 1)
    assert (views.name, views.waiting) == (VIEWS, 1)
    assert views.lag is not None
    assert views.lag > timedelta(0)


def test_a_consumer_that_skips_applies_only_what_comes_later(market):
    # given
    market.run("run", seeing(21))
    # when
    skip_events(market.dsn, VIEWS)
    caught_up(market, "catch_up")
    market.run("run", seeing(22))
    caught_up(market, "catch_up")
    # then
    assert market.columns(OrderViews, *SEEN) == [(key(22), 1)]


def test_a_skip_waits_for_the_transactions_that_began_before_the_last_event(market):
    # given
    with open_transaction(market):
        market.run("run", seeing(21))
        # when
        with pytest.raises(RunTimeout, match="was not moved: a transaction") as raised:
            skip_events(market.dsn, VIEWS, timeout="100ms")
    # then
    assert raised.value.usecase == "platina consumers skip"
    assert consumers(market.dsn) == ()


def test_a_skip_waits_for_the_last_event_and_not_for_the_first(market):
    # given: a transaction that began between the two
    market.run("run", seeing(21))
    until_all_is_visible(market.dsn)
    with open_transaction(market):
        market.run("run", seeing(22))
        # when / then
        with pytest.raises(RunTimeout):
            skip_events(market.dsn, VIEWS, timeout="100ms")
    skip_events(market.dsn, VIEWS)


def test_a_skip_leaves_the_events_of_an_open_transaction(market):
    # given
    market.run("run", seeing(21))
    with open_transaction(market) as open_one:
        # when
        skip_events(market.dsn, VIEWS)
        place = place_of(market, VIEWS)
        emit_in(open_one, 22)
    caught_up(market, "catch_up")
    # then: every event of the transactions before it is skipped, whatever its number
    assert place is not None
    assert place[1] == 2**63 - 1
    assert market.columns(OrderViews, *SEEN) == [(key(22), 1)]


def test_a_forgotten_consumer_builds_its_read_model_from_the_start(market):
    # given
    market.run("run", seeing(21))
    caught_up(market, "catch_up")
    market.execute("DELETE FROM order_views")
    # when
    forget_consumer(market.dsn, VIEWS)
    caught_up(market, "catch_up")
    # then
    assert market.columns(OrderViews, *SEEN) == [(key(21), 1)]


def test_a_place_from_another_server_stops_the_consumer(market):
    # given
    market.run("run", seeing(21))
    caught_up(market, "catch_up")
    market.execute("UPDATE platina_internal.consumer SET xid = '9000000000000'")
    # when / then
    with pytest.raises(ConsumerStopped, match="which this server has not begun"):
        caught_up(market, "catch_up")


def test_events_from_another_server_stop_a_consumer_without_a_place(market):
    # given
    market.run("run", seeing(21))
    market.execute("UPDATE platina_internal.event_log SET xid = '9000000000000'")
    # when / then
    with pytest.raises(ConsumerStopped, match="at transaction 9000000000000, which this server"):
        caught_up(market, "catch_up")


def test_the_read_uses_the_key_of_the_log(market):
    # given: enough rows that reading them all is the worse plan
    aged_events(market.dsn, 60_000)
    # when / then
    assert "event_log" not in market.tables_read_whole(market.reading(VIEWS))
