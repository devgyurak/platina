"""Inline projections through ``App`` on PostgreSQL (#23, design 4.10, ADR-0018)."""

from decimal import Decimal

import pytest

from platina import Attempt, NotFound, RetryExhausted
from tests.market.spending import NotesByText, OrderNotes, UserSpending
from tests.support.commits import key
from tests.support.event_log import noting, paying, seeing
from tests.support.market import (
    Broken,
    Recorder,
    cancel_while_it_loads,
    errors,
    round_trips,
)

both = pytest.mark.parametrize("variant", ["run", "run_sync"])

SPENT = ("user_id", "total_amount", "total_currency", "payments", "greetings", "last", "version")


@both
def test_the_first_event_adds_the_row_with_its_starting_values(market, variant):
    # given
    market.execute("UPDATE orders SET total_amount = 7")
    # when
    market.run(variant, paying(21))
    # then
    assert market.columns(UserSpending, *SPENT) == [(key(1), Decimal(7), "KRW", 1, 0, "paid", 1)]


@both
def test_later_events_add_to_the_row_and_move_its_version(market, variant):
    # given
    market.execute("UPDATE orders SET total_amount = 7")
    # when
    market.run(variant, paying(21))
    market.run(variant, paying(22))
    market.run(variant, noting(22))
    # then
    assert market.columns(UserSpending, *SPENT) == [(key(1), Decimal(14), "KRW", 2, 1, "paid", 3)]


def test_two_events_of_one_run_write_their_row_once(market):
    # when
    market.run("run", noting(22))
    # then
    assert market.columns(OrderNotes, "order_id", "notes") == [(key(22), 2)]
    assert market.columns(NotesByText, "text", "notes") == [("first", 1)]


def test_projections_take_no_round_trip_of_their_own(market):
    # when
    with round_trips() as sent:
        market.run("run", paying(21))
    # then
    assert len(sent) == 2


def test_a_run_that_fails_leaves_the_read_models_as_they_were(market):
    # when
    with pytest.raises(NotFound):
        market.run("run", noting(99))
    # then
    assert market.columns(OrderNotes, "order_id") == []


def test_no_increment_is_lost_and_none_is_counted_twice_between_runs_at_once(market):
    # given
    recorder = Recorder()
    # when: all of them write one row, so some may run out of attempts
    ended = market.watched_by(recorder).together([noting(21), noting(22)] * 6)
    # then
    committed = len(ended) - len(errors(ended))
    assert committed >= 1
    assert market.columns(NotesByText, "notes") == [(committed,)]
    assert market.columns(UserSpending, "greetings") == [(committed,)]
    assert recorder.outcomes().count("committed") == committed
    assert set(errors(ended)) <= {RetryExhausted}


def test_a_conflict_names_the_projection_whose_row_another_transaction_wrote(market):
    # given
    recorder = Recorder()
    market.run("run", noting(22))
    # when
    with market.while_written("UPDATE notes_by_text SET notes = 5"):
        market.watched_by(recorder).run("run_sync", noting(21))
    # then
    everything = (
        "tests.market.spending.notes_by_text",
        "tests.market.spending.order_notes",
        "tests.market.spending.user_greetings",
    )
    assert recorder.last.attempts == (
        Attempt("conflict", "40001", everything, ("tests.market.spending.notes_by_text",)),
        Attempt("committed", None, everything),
    )
    assert market.columns(NotesByText, "notes") == [(6,)]


def test_a_failed_run_is_reported_with_its_error(market):
    # given
    recorder = Recorder()
    # when
    with pytest.raises(NotFound) as raised:
        market.watched_by(recorder).run("run", noting(99))
    # then
    assert (recorder.last.usecase, recorder.last.error) == (
        "tests.market.paying.note",
        raised.value,
    )
    assert recorder.outcomes() == ["failed"]


def test_a_run_that_is_cancelled_is_reported_with_its_attempt(market):
    # given
    recorder = Recorder()
    # when
    cancel_while_it_loads(market.watched_by(recorder), paying(21))
    # then
    assert recorder.outcomes() == ["cancelled"]


@both
def test_an_observer_that_fails_changes_nothing(market, variant, caplog):
    # given
    recorder = Recorder()
    # when
    result = market.watched_by(Broken(), recorder).run(variant, seeing(21))
    # then
    assert result.events
    assert recorder.last.seconds > 0
    assert "cannot take tests.market.paying.see" in caplog.text
