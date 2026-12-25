"""Making jobs, taking them and writing down how they ended (#32, ADR-0021)."""

from datetime import timedelta

import pytest

from platina import (
    ConsumerStopped,
    DomainError,
    NotFound,
    OutcomeUnknown,
    RetryExhausted,
    RetryLater,
    RunTimeout,
    UsageError,
)
from platina.core.engine.commands import Ran, Result
from platina.core.engine.jobs import (
    DONE,
    THEN,
    Ended,
    complete,
    hand_out,
    judge,
    settle,
    take_jobs,
)
from platina.core.errors import DatabaseError
from tests.support.jobs import (
    DIALECT,
    JOB,
    OK,
    PROCESSES,
    answered,
    ends_without_a_connection,
    fails,
    given_back_by_a_worker_told_to_end,
    lease_of,
    lost,
    names,
    nth,
    reported_by_a_worker_told_to_end,
    rows,
    unreachable,
    written,
    written_down_as_the_worker_is_told_to_end,
    written_down_by_a_worker_told_to_end,
)
from tests.support.replay import statements_of

APPROVE = PROCESSES["approve"]
SECOND = timedelta(seconds=1)
MINUTE = timedelta(minutes=1)
NONE = timedelta(0)
RAN = Ran((OK,) * 4)


class Later(DomainError, retry_later=RetryLater(max_attempts=3, within="30min")): ...


class Never(DomainError): ...


# --------------------------------------------------------------------------- events to jobs


@pytest.mark.parametrize(
    ("row", "outcome", "events", "more", "lag", "held"),
    [
        ((None, 0, False, 0, None, None), "idle", 0, False, None, None),
        ((None, 0, False, 0, None, 9.0), "idle", 0, False, 9, 9),
        ((None, 5, True, 2, None, None), "applied", 2, False, None, None),
        ((None, 1000, True, 2, 3.0, 1.0), "applied", 2, True, 3, 1),
        ((None, 5, False, 0, None, None), "moved", 0, False, None, None),
    ],
)
def test_a_pass_over_the_event_log(row, outcome, events, more, lag, held):
    # when
    _, ended = answered(hand_out(APPROVE, ["shop.Paid"], DIALECT), rows(row))
    # then
    assert (ended.outcome, ended.events, ended.more) == (outcome, events, more)
    assert ended.lag == (lag and timedelta(seconds=lag))
    assert ended.held == (held and timedelta(seconds=held))


def test_a_copied_database_stops_the_handler():
    # when
    _, ended = answered(hand_out(APPROVE, [], DIALECT), rows(("900", 0, False, 0, None, None)))
    # then
    assert ended.outcome == "stopped"
    assert isinstance(ended.error, ConsumerStopped)
    assert "the handler tests.bank.handlers.approve stopped" in str(ended.error)
    assert "transaction 900" in str(ended.error)


@pytest.mark.parametrize(
    ("replies", "outcome"),
    [
        ([lost()], "failed"),
        ([fails("57P01"), RAN], "failed"),
        ([fails("40P01"), RAN], "moved"),
        ([fails("42P01"), RAN], "stopped"),
    ],
)
def test_a_pass_that_fails_changes_nothing(replies, outcome):
    # when
    _, ended = answered(hand_out(APPROVE, [], DIALECT), *replies)
    # then
    assert (ended.outcome, ended.events) == (outcome, 0)


# --------------------------------------------------------------------------- taking


def test_the_jobs_come_in_the_order_they_are_to_be_done():
    # given
    later, first = JOB._replace(seq=9), JOB._replace(seq=8)
    # when
    _, taken = answered(take_jobs(THEN, ["x"], 5, MINUTE, DIALECT, keyed=True), rows(later, first))
    # then
    assert taken.jobs == (first, later)
    assert taken.error is None


def test_a_take_that_put_jobs_aside_says_to_look_again():
    # given
    reply = Ran((Result("BEGIN"), Result("UPDATE 1", [(7,)]), Result("UPDATE 0"), Result("COMMIT")))
    # when
    _, taken = answered(take_jobs(THEN, ["x"], 5, MINUTE, DIALECT, keyed=True), reply)
    # then
    assert (taken.jobs, taken.more) == ((), True)


@pytest.mark.parametrize(
    ("replies", "passing"),
    [([lost()], True), ([fails("53300"), RAN], True)],
)
def test_a_take_that_the_database_could_not_do_is_repeated(replies, passing):
    # when
    _, taken = answered(take_jobs(THEN, ["x"], 5, MINUTE, DIALECT, keyed=True), *replies)
    # then
    assert taken.jobs == ()
    assert type(taken.error) is DatabaseError
    assert taken.passing == passing


UNREADABLE = Ran((OK, Result("UPDATE 1", DatabaseError("not text", sqlstate="22P02")), OK))


@pytest.mark.parametrize("replies", [[fails("42P01"), RAN], [fails("42501"), RAN], [UNREADABLE]])
def test_a_take_that_cannot_succeed_stops_and_names_the_table(replies):
    # when
    _, taken = answered(take_jobs(THEN, ["x"], 5, MINUTE, DIALECT, keyed=True), *replies)
    # then
    assert (taken.jobs, taken.passing) == ((), False)
    assert isinstance(taken.error, ConsumerStopped)
    assert "jobs of `then` stopped: its jobs in platina_internal.job cannot be" in str(taken.error)


def test_a_pass_whose_answer_cannot_be_read_stops():
    # when
    _, ended = answered(hand_out(APPROVE, [], DIALECT), UNREADABLE)
    # then
    assert ended.outcome == "stopped"
    assert isinstance(ended.error, ConsumerStopped)


@pytest.mark.parametrize(
    ("handler", "app", "usecase", "seconds"),
    [
        ("tell", None, None, 30 + 60),
        ("approve", None, None, 0.5 + 60),
        (None, None, None, 60),
        ("tell", 5 * MINUTE, None, 30 + 300),
        ("tell", 5 * MINUTE, 10 * MINUTE, 30 + 600),
        (None, None, 10 * MINUTE, 600),
    ],
)
def test_a_lease_outlasts_the_handler_and_the_run(handler, app, usecase, seconds):
    # when / then: with half a minute more
    assert lease_of(handler, app=app, usecase=usecase) == timedelta(seconds=seconds + 30)


# --------------------------------------------------------------------------- how it ended


@pytest.mark.parametrize(
    ("ended", "change"),
    [
        (None, "SET due_at = now() WHERE"),
        (
            Ended("later", Never("no"), SECOND),
            "SET due_at = now() + %s::interval, error = %s, failures = %s, "
            "failed_at = coalesce(failed_at, now()) WHERE",
        ),
        (
            Ended("later", Never("no"), SECOND, counts=False),
            "SET due_at = now() + %s::interval, error = %s WHERE",
        ),
        (Ended("dead", Never("no")), "SET dead_at = now(), error = %s"),
    ],
)
def test_each_end_is_one_update(ended, change):
    # when
    ((command,), told) = answered(settle(JOB, ended, DIALECT), RAN)
    # then
    begin, update, commit = statements_of(command)
    assert (begin.sql, commit.sql) == ("BEGIN ISOLATION LEVEL READ COMMITTED", "COMMIT")
    assert change in update.sql
    assert told


def test_a_worker_that_is_told_to_end_still_gives_its_job_back():
    # when / then
    assert given_back_by_a_worker_told_to_end()[1:] == [
        "UPDATE platina_internal.job SET due_at = now() WHERE",
        "COMMIT",
    ]


@pytest.mark.parametrize(
    "write", [written_down_by_a_worker_told_to_end, written_down_as_the_worker_is_told_to_end]
)
def test_a_worker_that_is_told_to_end_writes_a_failure_down_once(write):
    # when
    sent = write(Ended("later", OSError("away"), timedelta(seconds=1)))
    # then
    assert sent[1:] == ["UPDATE platina_internal.job SET due_at = now() +", "COMMIT"]


@pytest.mark.thread_unsafe(reason="shortens a wait of the module")
def test_a_worker_that_is_told_to_end_does_not_wait_long_for_a_connection(monkeypatch):
    # given
    monkeypatch.setattr("platina.app.jobs._LAST_WORD", 0.05)
    # when / then
    assert ends_without_a_connection(DONE)


def test_the_plugins_hear_of_an_ending_that_was_written_as_the_last_word():
    # when / then
    assert reported_by_a_worker_told_to_end() == ["done"]


def test_a_done_job_wakes_the_next_one_of_its_key_in_a_statement_after_it():
    # when
    ((command,), told) = answered(settle(JOB, DONE, DIALECT), RAN)
    # then
    _, done, wake, commit = statements_of(command)
    assert "SET done_at = now(), dead_at = NULL, error = NULL" in done.sql
    assert "SET due_at = t.stored_at" in wake.sql
    assert commit.sql == "COMMIT"
    assert told


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (UsageError("no", hint="a hint"), "UsageError: no"),
        (Never("a\x00b\ud800"), "Never: ab?"),
        (Never("x" * 5000), "Never: " + "x" * 1993),
    ],
)
def test_the_stored_error_is_one_that_postgresql_can_hold(error, text):
    # when
    ((command,), _) = answered(settle(JOB, Ended("dead", error), DIALECT), RAN)
    # then
    assert statements_of(command)[1].params[0] == text


def test_an_end_that_cannot_be_told_is_told_again():
    # when
    commands, told = answered(
        settle(JOB, DONE, DIALECT), lost(), RAN, fails("57P01"), RAN, RAN, RAN
    )
    # then
    assert names(commands) == [
        "CommitBatch", "Sleep", "CommitBatch", "Rollback", "Sleep", "CommitBatch"
    ]  # fmt: skip
    assert told


def test_an_end_that_nobody_takes_is_left_to_the_lease():
    # when
    replies = [lost(), RAN, lost(), RAN, lost(), RAN, lost()]
    commands, told = answered(settle(JOB, DONE, DIALECT), *replies)
    # then
    assert len(written(commands)) == 4
    assert not told


def test_a_handler_without_a_use_case_claims_the_run_id_of_its_job():
    # when
    ((command,), told) = answered(complete(JOB, DIALECT), RAN)
    # then
    assert statements_of(command)[1].params == ("job:a-uuid",)
    assert "SET done_at" in statements_of(command)[2].sql
    assert told


def test_a_job_that_another_worker_completed_is_only_noted():
    # when
    commands, told = answered(complete(JOB, DIALECT), fails("23505"), RAN, RAN)
    # then
    assert written(commands) == ["INSERT INTO", "UPDATE platina_internal.job"]
    assert told


# --------------------------------------------------------------------------- after a failure

AWAY = DatabaseError("away", sqlstate="57P01")
GONE = unreachable()
UNSENT = DatabaseError("cannot adapt", sqlstate=None)
BUDGET = RunTimeout("over", budget=SECOND, stage="load")
OWN = RetryLater(max_attempts=3, within="1h")


@pytest.mark.parametrize(
    "error", [AWAY, GONE, BUDGET, RetryExhausted("conflicts"), OutcomeUnknown("lost", run_id="7")]
)
@pytest.mark.parametrize(
    ("attempt", "wait"), [(1, SECOND), (3, 4 * SECOND), (12, 5 * MINUTE), (5000, 5 * MINUTE)]
)
@pytest.mark.parametrize("handler", [None, OWN])
def test_what_the_database_could_not_do_is_tried_without_end(error, attempt, wait, handler):
    # when
    ended = judge(error, nth(attempt, failures=9, failing=1e6), handler, 0)
    # then
    assert ended == Ended("later", error, wait, counts=False)


@pytest.mark.parametrize(
    ("error", "attempt", "age", "verdict", "wait"),
    [
        (Never("no"), 1, 0, "dead", NONE),
        (ValueError("a bug"), 1, 0, "dead", NONE),
        (NotFound("no row"), 1, 0, "dead", NONE),
        (DatabaseError("no", sqlstate="23514"), 1, 0, "dead", NONE),
        (Later("wait"), 1, 0, "later", 10 * MINUTE),
        (Later("wait"), 2, 600, "later", 20 * MINUTE),
        (Later("wait"), 2, 1500, "later", 5 * MINUTE),
        (Later("wait"), 2, 1800, "dead", NONE),
        (Later("wait"), 3, 0, "dead", NONE),
    ],
)
def test_an_error_of_a_use_case_ends_the_job_unless_its_class_says_otherwise(
    error, attempt, age, verdict, wait
):
    # when
    ended = judge(error, nth(40, failures=attempt - 1, failing=age), None, 0)
    # then
    assert (ended.ending, ended.error) == (verdict, error)
    assert ended.wait == wait


@pytest.mark.parametrize(
    ("error", "attempt", "verdict", "wait"),
    [
        (ValueError("anything"), 1, "later", 20 * MINUTE),
        (TimeoutError(), 2, "later", 40 * MINUTE),
        (ValueError("anything"), 3, "dead", NONE),
        (Never("no"), 1, "dead", NONE),
        (Later("wait"), 1, "later", 10 * MINUTE),
        (UsageError("a mistake"), 1, "dead", NONE),
    ],
)
def test_an_error_of_a_handler_is_tried_again_within_its_retry(error, attempt, verdict, wait):
    # when
    ended = judge(error, nth(40, failures=attempt - 1), OWN, 0)
    # then
    assert ended.ending == verdict
    assert ended.wait == wait


def test_a_value_that_the_driver_cannot_send_is_a_mistake():
    # when / then
    assert judge(UNSENT, nth(1), None, 0) == Ended("dead", UNSENT)


def test_the_jitter_only_shortens_the_wait():
    # when / then
    assert judge(AWAY, nth(1), None, 1).wait == 0.9 * SECOND
