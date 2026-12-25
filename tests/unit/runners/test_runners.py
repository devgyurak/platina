"""The runners turn commands into round trips and report what happened (#19, design 10.5)."""

from datetime import UTC, datetime, timedelta

import pytest

from platina.core.engine.commands import (
    CommitBatch,
    ConnectionLost,
    DeadlineReached,
    FreshLsn,
    Pipeline,
    Ran,
    ResolveClaim,
    Result,
    Rollback,
    Sleep,
    StatementFailed,
)
from platina.core.engine.dialect import CompiledSQL, RemainingMs
from platina.core.errors import DatabaseError, UniqueViolation
from platina.drivers.interface import (
    Completed,
    DatabaseFault,
    Failed,
    Lost,
    SessionUnavailable,
    StatementResult,
    UnreadableRows,
)
from platina.runners._common import real_sources
from tests.support.runners import (
    DONE,
    SELECT,
    Asked,
    Script,
    Sleeps,
    asks,
    cancelled_during,
    cancelled_while_it_sleeps,
    drive,
)

both = pytest.mark.parametrize("variant", ["sync", "async"])

ROW = StatementResult("SELECT 1", 1, ((1,),))
FAULT = DatabaseFault(
    "23505", "duplicate key", "orders_pkey", "orders", "public", ValueError(), "nbtinsert.c"
)
GONE = DatabaseFault(None, "server closed the connection", None, None, None, OSError())
LONG = timedelta(minutes=5)
OVER = timedelta(0)
BUDGET = CompiledSQL(
    "SELECT set_config('statement_timeout', %s, true)", (RemainingMs.REMAINING_MS,)
)


@pytest.fixture
def sleeps(monkeypatch):
    """The runners' sleep, which writes down and does not wait."""
    found = Sleeps()
    monkeypatch.setattr("platina.runners.sync_.sleep", found.sync)
    monkeypatch.setattr("platina.runners.async_.sleep", found.anyio)
    return found


# --------------------------------------------------------------------------- replies


@both
def test_the_results_of_a_round_trip_reach_the_engine(variant):
    # given
    asked, script = Asked(), Script(Completed((ROW,)))
    # when
    result = drive(variant, asks(asked, Pipeline(SELECT)), script)
    # then
    assert result is DONE
    assert asked.replies == [Ran((Result("SELECT 1", ((1,),)),))]
    assert script.sent == [SELECT]
    assert script.log == ["open", "Completed", "release"]


@both
def test_a_failed_statement_is_reported_with_its_typed_error(variant):
    # given
    asked, script = Asked(), Script(Failed((ROW,), FAULT))
    # when
    drive(variant, asks(asked, Pipeline(SELECT)), script)
    # then
    (reply,) = asked.replies
    assert isinstance(reply, StatementFailed)
    assert isinstance(reply.error, UniqueViolation)
    assert (reply.at, reply.error.usecase, reply.deadline_passed) == (1, "pay", False)
    assert reply.source_file == "nbtinsert.c"


@both
def test_rows_that_cannot_be_read_are_an_error_in_their_result(variant):
    # given
    unreadable = StatementResult("SELECT 1", 1, UnreadableRows(GONE))
    asked, script = Asked(), Script(Completed((unreadable,)))
    # when
    drive(variant, asks(asked, Pipeline(SELECT)), script)
    # then
    (reply,) = asked.replies
    assert isinstance(reply, Ran)
    assert isinstance(reply.results[0].rows, DatabaseError)


@both
def test_one_session_serves_every_round_trip(variant):
    # given
    asked, script = Asked(), Script()
    commands = [Pipeline(SELECT), Rollback(SELECT), Pipeline(SELECT), CommitBatch(SELECT)]
    # when
    drive(variant, asks(asked, *commands), script)
    # then
    assert script.log == ["open", *["Completed"] * 4, "release"]


@pytest.mark.parametrize(
    ("command", "reply"),
    [(CommitBatch(SELECT), Lost((), GONE)), (Rollback(SELECT), Failed((), FAULT))],
    ids=["a lost connection", "a failed rollback"],
)
@both
def test_a_session_that_cannot_be_used_again_is_replaced(variant, command, reply):
    # given
    asked, script = Asked(), Script(reply)
    # when
    drive(variant, asks(asked, command, ResolveClaim(SELECT)), script)
    # then
    name = type(reply).__name__
    assert script.log == ["open", name, "release", "open", "Completed", "release"]


@both
def test_a_failed_statement_does_not_cost_the_session(variant):
    # given
    asked, script = Asked(), Script(Failed((), FAULT))
    # when
    drive(variant, asks(asked, Pipeline(SELECT), Rollback(SELECT)), script)
    # then
    assert script.log == ["open", "Failed", "Completed", "release"]


@both
def test_a_lost_connection_names_the_use_case(variant):
    # given
    asked = Asked()
    # when
    drive(variant, asks(asked, Pipeline(SELECT)), Script(Lost((), GONE)))
    # then
    (reply,) = asked.replies
    assert isinstance(reply, ConnectionLost)
    assert reply.error.usecase == "pay"
    assert reply.error.connection_lost


@both
def test_no_connection_to_be_had_is_a_lost_connection(variant):
    # given
    asked, script = Asked(), Script(opens=[SessionUnavailable(GONE)])
    # when
    drive(variant, asks(asked, Pipeline(SELECT), Pipeline(SELECT)), script)
    # then
    first, second = asked.replies
    assert isinstance(first, ConnectionLost)
    assert first.error.usecase == "pay"
    assert first.error.connection_lost
    assert isinstance(second, Ran)


@pytest.mark.thread_unsafe(reason="replaces the sleep of the runner modules")
@both
def test_a_sleep_waits_for_its_seconds(variant, sleeps):
    # given
    asked = Asked()
    # when
    drive(variant, asks(asked, Sleep(0.25), Sleep(3, bounded=False)), Script())
    # then
    assert sleeps.seconds == [0.25, 3]
    assert asked.replies == [Ran(), Ran()]


# --------------------------------------------------------------------------- the end of a run


@both
def test_an_exception_of_the_engine_gives_the_connection_back(variant):
    # given
    asked, script, error = Asked(), Script(), LookupError("mine")
    # when
    with pytest.raises(LookupError) as raised:
        drive(variant, asks(asked, Pipeline(SELECT), error=error), script)
    # then
    assert raised.value is error
    assert script.log == ["open", "Completed", "release"]


@both
def test_an_exception_of_the_driver_closes_the_engine_and_the_session(variant):
    # given
    asked, script = Asked(), Script(TypeError("a value that is no parameter"))
    # when
    with pytest.raises(TypeError):
        drive(variant, asks(asked, Pipeline(SELECT)), script)
    # then
    assert asked.closed
    assert script.log == ["open", "TypeError", "release"]


# --------------------------------------------------------------------------- the budget


@both
def test_the_time_that_is_left_is_bound_and_limits_the_wait_for_a_connection(variant):
    # given
    asked, script = Asked(), Script()
    # when
    drive(variant, asks(asked, Pipeline((BUDGET,))), script, LONG)
    # then
    ((statement,),) = script.sent
    ((milliseconds,), (timeout,)) = statement.params, script.timeouts
    assert 0 < int(str(milliseconds)) <= 300_000
    assert timeout is not None
    assert 0 < timeout <= 300


@both
def test_a_command_past_the_deadline_is_not_begun(variant):
    # given
    asked, script = Asked(), Script()
    commands = [Pipeline(SELECT), CommitBatch(SELECT), Sleep(0)]
    # when
    drive(variant, asks(asked, *commands), script, OVER)
    # then
    assert asked.replies == [DeadlineReached()] * 3
    assert script.log == []


@both
def test_what_the_deadline_does_not_apply_to_runs_after_it(variant):
    # given
    asked, script = Asked(), Script()
    commands = [Rollback(SELECT), ResolveClaim(SELECT), FreshLsn(SELECT), Sleep(0, bounded=False)]
    # when
    drive(variant, asks(asked, *commands), script, OVER)
    # then
    assert asked.replies == [Ran()] * 4
    assert script.timeouts == [None]


@pytest.mark.thread_unsafe(reason="replaces the sleep of the runner modules")
@both
def test_a_sleep_that_would_outlast_the_budget_is_not_begun(variant, sleeps):
    # given
    asked, script = Asked(), Script()
    # when
    drive(variant, asks(asked, Sleep(3600), Sleep(0)), script, LONG)
    # then
    assert asked.replies == [DeadlineReached(), Ran()]
    assert sleeps.seconds == [0]


@both
def test_a_failure_with_time_left_is_not_the_deadlines(variant):
    # given
    asked, script = Asked(), Script(Failed((), FAULT))
    # when
    drive(variant, asks(asked, Pipeline(SELECT)), script, LONG)
    # then
    (reply,) = asked.replies
    assert isinstance(reply, StatementFailed)
    assert not reply.deadline_passed
    assert not reply.error.connection_lost


@both
def test_no_connection_with_time_left_is_a_lost_connection(variant):
    # given
    asked, script = Asked(), Script(opens=[SessionUnavailable(GONE)])
    # when
    drive(variant, asks(asked, Pipeline(SELECT)), script, LONG)
    # then
    (reply,) = asked.replies
    assert isinstance(reply, ConnectionLost)
    assert reply.error.connection_lost


@pytest.mark.parametrize(
    ("opens", "error"),
    [([SessionUnavailable(GONE)], GONE.message), ([None], None)],
    ids=["none", "too late"],
)
@both
def test_a_wait_for_a_connection_that_took_the_rest_is_the_deadline(variant, opens, error):
    # given: the wait outlasts the budget
    asked = Asked()
    script = Script(opens=opens, opens_after=0.05)
    # when
    drive(variant, asks(asked, Pipeline(SELECT)), script, timedelta(seconds=0.02))
    # then
    (reply,) = asked.replies
    assert isinstance(reply, DeadlineReached)
    assert (reply.error and reply.error.args[0]) == error
    assert script.sent == []


@pytest.mark.parametrize("budget", [timedelta(days=25), timedelta.max], ids=["25 days", "max"])
@both
def test_a_budget_longer_than_postgresql_can_wait_is_bound_as_its_longest(variant, budget):
    # given: statement_timeout is an int4 of milliseconds
    asked, script = Asked(), Script()
    # when
    drive(variant, asks(asked, Pipeline((BUDGET,))), script, budget)
    # then
    ((statement,),) = script.sent
    assert statement.params == ("2147483647",)


# --------------------------------------------------------------------------- cancellation


@pytest.mark.parametrize("command", [CommitBatch(SELECT), Rollback(SELECT)])
def test_a_commit_or_a_rollback_is_finished_before_a_cancellation(command):
    # given
    asked, script = Asked(), Script()
    engine = asks(asked, command, Pipeline(SELECT))
    # when
    arrived = cancelled_during(engine, script)
    # then
    assert arrived
    assert asked.replies == [Ran()]
    assert script.log == ["open", "Completed", "release"]


def test_a_load_is_cut_off_by_a_cancellation():
    # given
    asked, script = Asked(), Script()
    # when
    arrived = cancelled_during(asks(asked, Pipeline(SELECT)), script)
    # then
    assert arrived
    assert asked.replies == []
    assert asked.closed
    assert script.log == ["open", "release"]


def test_a_sleep_is_cut_off_by_a_cancellation():
    # given
    asked = Asked()
    # when
    arrived = cancelled_while_it_sleeps(asks(asked, Sleep(60)), Script())
    # then
    assert arrived
    assert asked.closed


# --------------------------------------------------------------------------- the real sources


def test_the_real_sources_are_uuid7_the_time_in_utc_and_a_fraction():
    # given
    sources = real_sources()
    # when
    made, now, fraction = sources.ids(), sources.clock(), sources.jitter()
    # then
    assert made.version == 7
    assert now.tzinfo is UTC
    assert abs(now - datetime.now(UTC)) < timedelta(minutes=1)
    assert 0 <= fraction < 1
