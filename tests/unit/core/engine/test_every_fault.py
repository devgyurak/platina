"""A fault at every statement of a run (#17, design 11.4): it ends with a result if and only if it
committed, once, and leaves no transaction open."""

import pytest

from platina.core.errors import RunTimeout
from tests.support.replay import (
    BUDGETED,
    Fails,
    Late,
    Lost,
    assert_consistent,
    pay,
    points,
    replay,
)

POINTS = points(BUDGETED)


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
