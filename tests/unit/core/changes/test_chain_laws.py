"""The laws of ``chain`` (design 11.3), over random carts and random steps.

The reference model (``tests/support/changes.py``) writes tables kept as dictionaries, with code of
its own: writing each step's changes in turn is what ``chain`` has to equal.
"""

from hypothesis import given
from hypothesis import strategies as st

from tests.support.changes import (
    carts,
    delete_after,
    read_by_alias,
    rows_written,
    run_steps,
    shown,
    steps,
)
from tests.support.parcels import parcel_moves, stale_reads

_plans = st.lists(steps(), max_size=4)


@given(carts(), _plans)
def test_the_changes_of_a_chain_equal_its_steps_applied_in_turn(cart, plans):
    # when
    outcome = run_steps(cart, plans)
    # then
    assert outcome.chained == outcome.stepwise


@given(carts(), _plans)
def test_the_view_shows_the_rows_the_changes_write(cart, plans):
    # when
    outcome = run_steps(cart, plans)
    # then
    assert outcome.shown == outcome.chained


@given(carts(), _plans)
def test_a_step_reads_the_latest_values(cart, plans):
    # when
    outcome = run_steps(cart, plans)
    # then
    assert outcome.notes[0] == outcome.notes[1]


@given(carts(), _plans)
def test_a_name_from_before_a_step_is_refused_or_gives_the_latest_value(cart, plans):
    # when
    found = read_by_alias(cart, plans)
    # then
    assert all(found)


@given(carts(), _plans)
def test_a_chain_writes_every_row_at_most_once(cart, plans):
    # when
    outcome = run_steps(cart, plans)
    # then
    assert set(rows_written(outcome.changes)) <= {1}


@given(carts(), _plans)
def test_a_chain_that_ends_in_a_delete_is_the_delete(cart, plans):
    # when
    changes = delete_after(cart, plans)
    # then
    assert shown(changes) == ["delete Cart"]


@given(moves=parcel_moves(), passed=st.booleans())
def test_no_object_the_use_case_could_have_kept_is_ever_stale(moves, passed):
    # when: every object readable before or between the steps is kept and read after each step
    stale = stale_reads(moves, passed=passed)
    # then
    assert stale == []
