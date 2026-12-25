"""A fault at every statement of a run (#17, design 11.4): it ends with a result if and only if it
committed, once, and leaves no transaction open."""

from dataclasses import replace

import pytest

from platina.core.errors import RunTimeout
from tests.support.replay import (
    BUDGETED,
    CALLER,
    Fails,
    Late,
    Lost,
    assert_consistent,
    eventful,
    eventful_and_more,
    followed,
    pay,
    points,
    points_of,
    replay,
    row_set,
    tick,
)

POINTS = points(BUDGETED)
CALLER_POINTS = points(BUDGETED, CALLER)
EVENT_POINTS = points_of(BUDGETED, CALLER, eventful(), eventful_and_more())
THEN_POINTS = points(BUDGETED, CALLER, followed())
TICK_POINTS = points(BUDGETED, CALLER, tick())
ROW_SET_POINTS = points(BUDGETED, given=row_set())


def test_the_points_are_every_statement_of_the_run():
    # when
    trace = replay(pay(), settings=BUDGETED)
    # then
    assert trace.names == ["Pipeline", "Pipeline", "CommitBatch"]
    assert len(POINTS) == 4 + 2 + 6


@pytest.mark.parametrize("sqlstate", ["40001", "40P01", "23505", "23514", "57014", "XX000"])
@pytest.mark.parametrize(("command", "at"), POINTS)
def test_a_failing_statement_never_leaves_a_half_done_run(command, at, sqlstate):
    # when
    trace = replay(pay(), {command: Fails(sqlstate, at)}, settings=BUDGETED)
    # then
    assert_consistent(trace)


@pytest.mark.parametrize("sqlstate", ["40001", "40P01"])
@pytest.mark.parametrize(("command", "at"), POINTS)
def test_a_conflict_at_any_statement_ends_in_one_commit(command, at, sqlstate):
    # when
    trace = replay(pay(), {command: Fails(sqlstate, at)}, settings=BUDGETED)
    # then
    after_commit = (command, at) == POINTS[-1]
    assert trace.committed
    assert trace.attempts() == 2 - after_commit


@pytest.mark.parametrize("sqlstate", ["40001", "40P01"])
@pytest.mark.parametrize(("command", "at"), ROW_SET_POINTS)
def test_a_retry_asks_the_function_of_a_row_set_again_with_a_later_clock(command, at, sqlstate):
    # given
    given = row_set()
    # when
    trace = replay(given, {command: Fails(sqlstate, at)}, settings=BUDGETED)
    # then
    after_commit = (command, at) == ROW_SET_POINTS[-1]
    assert_consistent(trace)
    assert trace.attempts() == 2 - after_commit
    assert len(set(given.calls)) == len(given.calls) == 2 - (after_commit or command == 0)


@pytest.mark.parametrize("committed", [True, False])
@pytest.mark.parametrize(("command", "at"), POINTS)
def test_a_connection_lost_at_any_statement_is_resolved(command, at, committed):
    # when
    trace = replay(pay(), {command: Lost(at, committed)}, settings=BUDGETED)
    # then
    assert_consistent(trace)
    assert trace.committed == (command == 2)


@pytest.mark.parametrize("second", [Fails("40001"), Fails("XX000"), Lost(), Lost(committed=True)])
@pytest.mark.parametrize("command", range(3, 9))
def test_a_second_fault_after_a_lost_commit_is_consistent_too(command, second):
    # when
    trace = replay(pay(), {2: Lost(at=4), command: second}, settings=BUDGETED)
    # then
    assert_consistent(trace)


@pytest.mark.parametrize("command", [0, 1, 2])
def test_a_deadline_before_any_round_trip_is_a_timeout(command):
    # when
    trace = replay(pay(), {command: Late()}, settings=BUDGETED)
    # then
    assert isinstance(trace.error, RunTimeout)
    assert (trace.committed, trace.open) == (False, False)


# --------------------------------------------------------------------------- a caller's key


@pytest.mark.parametrize("fault", [Fails("40001"), Fails("XX000"), Lost(), Lost(committed=True)])
@pytest.mark.parametrize(("command", "at"), CALLER_POINTS)
def test_a_run_with_a_key_is_consistent_after_a_fault_anywhere(command, at, fault):
    # when
    trace = replay(pay(), {command: replace(fault, at=at)}, settings=BUDGETED, run_id=CALLER)
    # then
    assert_consistent(trace, CALLER)


@pytest.mark.parametrize("fault", [Fails("40001"), Fails("XX000"), Lost(), Lost(committed=True)])
@pytest.mark.parametrize(("command", "at"), TICK_POINTS)
def test_a_run_that_keeps_created_keys_is_consistent_after_a_fault_too(command, at, fault):
    # when
    trace = replay(tick(), {command: replace(fault, at=at)}, settings=BUDGETED, run_id=CALLER)
    # then
    assert_consistent(trace, CALLER)


@pytest.mark.parametrize("fault", [Fails("40001"), Fails("XX000"), Lost(), Lost(committed=True)])
@pytest.mark.parametrize(("given", "command", "at"), EVENT_POINTS)
def test_a_run_with_events_and_projections_is_consistent_after_a_fault_anywhere(
    given, command, at, fault
):
    # when
    trace = replay(given, {command: replace(fault, at=at)}, settings=BUDGETED, run_id=CALLER)
    # then
    assert_consistent(trace, CALLER)
    assert trace.names.count("CommitBatch") == len(trace.journal) - (command == 0)


@pytest.mark.parametrize("fault", [Fails("40001"), Fails("XX000"), Lost(), Lost(committed=True)])
@pytest.mark.parametrize(("command", "at"), THEN_POINTS)
def test_a_run_that_others_follow_is_consistent_after_a_fault_anywhere(command, at, fault):
    # when
    trace = replay(followed(), {command: replace(fault, at=at)}, settings=BUDGETED, run_id=CALLER)
    # then
    assert_consistent(trace, CALLER)


@pytest.mark.parametrize("fault", [Lost(at=1), Fails("XX000", at=1)])
def test_the_result_of_a_lost_commit_is_read_again_after_a_fault(fault):
    # when
    trace = replay(pay(), {2: Lost(committed=True, at=6), 5: fault}, run_id=CALLER)
    # then
    assert_consistent(trace, CALLER)
    assert trace.names.count("StoredResult") == 2
    assert trace.value().already_done
