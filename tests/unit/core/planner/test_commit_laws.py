"""Laws of the commit planner over generated commits (#15, design 11.3)."""

from hypothesis import assume, given

from tests.support.commits import (
    Commit,
    Node,
    commits,
    has_an_order,
    planned_or_none,
    replay,
)


@given(commit=commits())
def test_a_plan_breaks_no_constraint_and_writes_what_the_changes_say(commit: Commit):
    # given
    planned = planned_or_none(commit)
    assume(planned is not None)
    assert planned is not None
    # when
    replayed = replay(commit, planned)
    # then
    assert replayed.violations == ()
    assert replayed.final == commit.expected


@given(commit=commits(classes=(Node,), most=5))
def test_a_cycle_is_reported_exactly_when_no_order_of_the_rows_is_valid(commit: Commit):
    # when
    planned = planned_or_none(commit)
    # then
    assert (planned is not None) == has_an_order(commit)


@given(commit=commits(most=4, delete_roots=False))
def test_a_cycle_is_exact_when_every_row_is_known(commit: Commit):
    # when: no root is deleted, so no row is in the way that nobody loaded
    planned = planned_or_none(commit)
    # then
    assert (planned is not None) == has_an_order(commit)
