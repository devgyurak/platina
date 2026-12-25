"""``TestApp`` on PostgreSQL (#27): the clock, the round trips and the pause after a load."""

import asyncio
import threading
from datetime import UTC, datetime, timedelta, timezone

import anyio
import pytest

from platina import REPEATABLE_READ, TxDefaults, UsageError
from platina.testing import TestApp
from tests.support.rows import each
from tests.support.testkit import (
    Recorder,
    both_async,
    both_sync,
    commits,
    connections,
    held_until,
    seats,
    venue_app,
)
from tests.support.venue import FREE, NEAR, Venue, buying, fill_venue, holding
from tests.venue.models import Hold
from tests.venue.usecases import SeatUnavailable, hold_seat

AT = datetime(2030, 1, 2, 3, 4, tzinfo=UTC)


@pytest.fixture
def venue(templates):
    with templates.copy(fill_venue) as dsn:
        yield Venue(dsn)


@pytest.fixture
def app(venue):
    return TestApp(venue_app(), venue.dsn)


# --------------------------------------------------------------------------- the clock


@pytest.mark.parametrize("at", [AT, AT.astimezone(timezone(timedelta(hours=9)))])
def test_a_frozen_now_is_what_the_use_case_gets(venue, app, at):
    # when
    with app.freeze_now(at):
        app.run_sync(holding(FREE, 1))
    # then
    assert venue.rows(Hold, "expires_at") == [(AT + timedelta(minutes=15),)]


def test_the_clock_goes_on_after_the_block(venue, app):
    # when
    with app.freeze_now(AT):
        pass
    app.run_sync(holding(FREE, 1))
    # then
    assert venue.rows(Hold, "expires_at") < [(AT,)]


def test_the_innermost_time_counts_and_other_apps_keep_theirs(venue, app):
    # given
    other = TestApp(venue_app(), venue.dsn)
    # when
    with (
        app.freeze_now(AT - timedelta(days=1)),
        app.freeze_now(AT),
        other.freeze_now(AT + timedelta(days=9)),
    ):
        app.run_sync(holding(FREE, 1))
    # then
    assert venue.rows(Hold, "expires_at") == [(AT + timedelta(minutes=15),)]


@pytest.mark.parametrize("at", [datetime(2030, 1, 2), "2030-01-02"])
def test_a_time_without_a_zone_is_refused(app, at):
    # when / then
    with pytest.raises(UsageError, match="takes an aware datetime"), app.freeze_now(at):
        pass


# --------------------------------------------------------------------------- round trips


def test_the_round_trips_of_a_block_are_listed(app):
    # when: the seat, its row sets, the commit
    with app.expect_roundtrips(max=3) as sent:
        app.run_sync(holding(FREE, 1))
    # then
    assert sent[0][0] == "BEGIN ISOLATION LEVEL SERIALIZABLE"
    assert commits(sent) == [0, 0, 1]


def test_more_round_trips_than_expected_fail_and_are_shown(app):
    # when
    with pytest.raises(AssertionError) as raised, app.expect_roundtrips(max=2):
        anyio.run(app.run, holding(FREE, 1))
    # then
    message = str(raised.value)
    assert message.startswith("3 round trips, and at most 2 expected:\n  1. BEGIN")
    assert "COMMIT" in message


def test_an_error_of_the_block_is_not_replaced(app):
    # when / then
    with pytest.raises(SeatUnavailable), app.expect_roundtrips(max=0):
        app.run_sync(holding(56, 1))


# --------------------------------------------------------------------------- the pause


@pytest.mark.parametrize("together", [both_async, both_sync])
def test_two_runs_that_have_both_loaded_conflict(venue, app, together):
    # when: two seats too near each other
    ended = together(app, holding(FREE, 1), holding(NEAR, 2))
    # then
    assert ended == ["SeatUnavailable", "committed"]
    assert len(venue.rows(Hold, "seat_id")) == 1
    assert app.stats.retries(hold_seat) >= 1  # the database may refuse a retry too
    assert app.stats.serialization_failures() >= 1


def test_a_run_that_nobody_lets_go_on_fails(venue, app):
    # when
    with pytest.raises(AssertionError, match=r"waited 0\.05 s after its load"):
        held_until(app, threading.Event(), holding(FREE, 1), timeout=0.05)
    with pytest.raises(AssertionError, match=r"waited 0\.05 s after its load"):
        held_until(app, anyio.Event(), holding(FREE, 1), timeout=0.05)
    # then
    assert venue.rows(Hold, "seat_id") == []


def test_a_use_case_that_refuses_still_comes_to_the_meeting(app):
    # when: the second holds a blocked seat
    ended = both_sync(app, holding(FREE, 1), holding(56, 2))
    # then
    assert ended == ["SeatUnavailable", "committed"]


def test_each_way_to_run_has_its_own_meetings(app):
    # when / then
    with pytest.raises(UsageError, match="run_sync cannot wait at a Barrier"):
        held_until(app, asyncio.Barrier(2), holding(FREE, 1), sync=True)
    with pytest.raises(UsageError, match="run cannot wait at a Barrier"):
        held_until(app, threading.Barrier(2), holding(FREE, 1), sync=False)


# --------------------------------------------------------------------------- the app


def test_it_keeps_the_observers_and_leaves_no_connection(venue):
    # given
    recorder = Recorder()
    app = TestApp(venue_app(recorder), venue.dsn)
    # when
    app.run_sync(buying(11, "ten"))
    anyio.run(app.run, buying(12, "ten"))
    # then
    assert each(recorder.reports, "usecase") == ["tests.venue.usecases.checkout"] * 2
    assert app.stats.reports == recorder.reports
    assert connections(venue.dsn) == 0


def test_it_keeps_the_defaults(venue):
    # given
    declared = venue_app(defaults=TxDefaults(isolation=REPEATABLE_READ))
    app = TestApp(declared, venue.dsn)
    # when
    with app.expect_roundtrips(max=3) as sent:
        app.run_sync(buying(11, "ten"))
    # then
    assert sent[0][0] == "BEGIN ISOLATION LEVEL REPEATABLE READ"


def test_a_query_does_not_wait_after_a_load(venue, app):
    # when / then
    with app.pause_after_load(threading.Event(), timeout=0), app.expect_roundtrips(max=1):
        assert seats(app) == [51, 52, 53, 54, 55, 56]
