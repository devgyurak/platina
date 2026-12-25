"""One pass of a consumer, reply by reply (#31, design 8.4, ADR-0020)."""

from datetime import timedelta

import pytest

from platina import ConsumerStopped
from platina.core.engine.commands import (
    CommitBatch,
    ConnectionLost,
    Pipeline,
    Ran,
    Result,
    Rollback,
    StatementFailed,
)
from tests.support.consuming import DONE, kinds, log, passed, places, texts, view
from tests.support.replay import error_of

WROTE = Ran((DONE, DONE, DONE, DONE))
"""A commit of the place and one row."""
MOVED_ON = Ran((DONE, DONE, DONE))
BROKEN = '{"order_id": 5}'


def refused(state, at=2):
    return StatementFailed((DONE,) * at, error_of(state))


def test_the_events_and_the_new_place_are_one_repeatable_read_transaction():
    # when
    (reading, writing), ended = passed(log(view(21), view(22), view(21)), WROTE)
    # then
    assert isinstance(reading, Pipeline)
    assert reading.statements[0].sql == "BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY"
    assert isinstance(writing, CommitBatch)
    begin, move, upsert, commit = texts(writing)
    assert (begin, commit) == ("BEGIN ISOLATION LEVEL REPEATABLE READ", "COMMIT")
    assert "platina_internal.consumer" in move
    assert upsert.startswith('INSERT INTO "order_views"')
    assert writing.statements[2].params[1] == [2, 1]
    assert places([writing]) == [("100", "103")]
    assert (ended.outcome, ended.events, ended.more, ended.lag) == ("applied", 3, False, None)


def test_a_log_without_a_new_event_is_only_read():
    # when
    commands, ended = passed(log())
    # then
    assert (len(commands), ended.outcome, ended.lag) == (1, "idle", None)


def test_events_of_other_types_move_the_consumer_too():
    # when
    commands, ended = passed(log(upto=140, more=3.0), MOVED_ON)
    # then
    assert places(commands) == [("100", "140")]
    assert (ended.outcome, ended.events, ended.more) == ("applied", 0, True)
    assert ended.lag == timedelta(seconds=3)


def test_an_event_that_waits_for_an_older_transaction_is_reported():
    # when
    _, ended = passed(log(held=7.0))
    # then
    assert (ended.outcome, ended.held, ended.lag) == (
        "idle",
        timedelta(seconds=7),
        timedelta(seconds=7),
    )


# --------------------------------------------------------------------------- an event that fails


def test_an_event_that_cannot_be_read_stops_the_consumer_right_before_it():
    # when
    commands, ended = passed(log(view(), view(), BROKEN, view()), WROTE)
    # then
    assert places(commands) == [("100", "102")]
    assert (ended.outcome, ended.events, ended.lag) == ("stopped", 2, timedelta(seconds=7))
    assert isinstance(ended.error, ConsumerStopped)
    assert "tests.market.events.OrderSeen, xid 103, seq 1" in str(ended.error)
    assert ended.error.__cause__ is not None


def test_a_first_event_that_cannot_be_read_writes_nothing():
    # when
    commands, ended = passed(log(BROKEN, view()))
    # then
    assert (len(commands), ended.outcome, ended.events) == (1, "stopped", 0)


def test_events_the_database_refuses_together_are_applied_one_by_one():
    # when: the second one is the cause
    commands, ended = passed(
        log(view(), view(), view()),
        refused("22003"),
        DONE_ROLLBACK,
        WROTE,
        refused("22003"),
        DONE_ROLLBACK,
    )
    # then
    assert kinds(commands) == [
        Pipeline,
        CommitBatch,
        Rollback,
        CommitBatch,
        CommitBatch,
        Rollback,
    ]
    assert places(commands) == [("100", "103"), ("100", "101"), ("101", "102")]
    assert (ended.outcome, ended.events, ended.lag) == ("stopped", 1, timedelta(seconds=8))
    assert "xid 102, seq 1" in str(ended.error)


def test_events_that_only_fail_together_are_applied():
    # when
    _, ended = passed(log(view(), view()), refused("22003"), DONE_ROLLBACK, WROTE, WROTE)
    # then
    assert (ended.outcome, ended.events, ended.error) == ("applied", 2, None)


# --------------------------------------------------------------------------- everything else


@pytest.mark.parametrize(
    "reply", [refused("23502", at=1), refused("40001", at=1), refused("40P01")]
)
def test_a_faster_worker_or_a_conflict_leaves_the_pass_without_effect(reply):
    # when
    commands, ended = passed(log(view()), reply, DONE_ROLLBACK)
    # then
    assert isinstance(commands[-1], Rollback)
    assert (ended.outcome, ended.events) == ("moved", 0)


@pytest.mark.parametrize(
    "replies",
    [
        (ConnectionLost((), error_of("08006")),),
        (StatementFailed((), error_of("57P01")),),
        (log(view()), ConnectionLost((DONE, DONE, DONE), error_of(None))),
        (log(view()), refused("53100"), Ran((DONE,))),
        (log(view()), refused("25006", at=1), Ran((DONE,))),
    ],
)
def test_a_database_that_is_away_is_tried_again(replies):
    # when
    _, ended = passed(*replies)
    # then
    assert (ended.outcome, ended.events) == ("failed", 0)
    assert ended.error is not None


def test_a_missing_value_in_the_read_model_is_no_faster_worker():
    # when: the statement after that of the place
    _, ended = passed(log(view()), refused("23502"), DONE_ROLLBACK, refused("23502"), DONE_ROLLBACK)
    # then
    assert (ended.outcome, ended.events) == ("stopped", 0)
    assert "xid 101, seq 1" in str(ended.error)


def test_a_conflict_while_events_are_applied_one_by_one_keeps_those_that_are():
    # when
    _, ended = passed(
        log(view(), view()), refused("22003"), DONE_ROLLBACK, WROTE, refused("40001"), DONE_ROLLBACK
    )
    # then
    assert (ended.outcome, ended.events, ended.lag) == ("moved", 1, timedelta(seconds=8))


@pytest.mark.parametrize(
    ("replies", "message"),
    [
        ((StatementFailed((DONE,), error_of("42P01")),), "platina internal-schema apply"),
        ((log(view()), refused("42501", at=1), Ran((DONE,))), "its place in the event log"),
        ((Ran((DONE, Result("SELECT", error_of("22P02")), DONE)),), "event log cannot be read"),
        ((log(ahead="900"),), "at transaction 900, which this server has not begun"),
        ((log(upto=140), refused("23514"), Ran((DONE,))), "its place in the event log"),
    ],
)
def test_a_consumer_that_cannot_work_at_all_stops_and_blames_no_event(replies, message):
    # when
    _, ended = passed(*replies)
    # then
    assert (ended.outcome, ended.events) == ("stopped", 0)
    assert ended.error is not None
    assert message in str(ended.error)
    assert "Event" not in dict(ended.error.details)


DONE_ROLLBACK = Ran((DONE,))
