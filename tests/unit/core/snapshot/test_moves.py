"""Move marks: per step, by object, gone when the step ends (#11, design 10.8)."""

from contextvars import Context

import pytest

from platina.core.snapshot.moves import in_step, is_moved, mark_moved
from tests.support.entities import Tag
from tests.support.snapshots import (
    after_a_failing_step_moved,
    after_a_nested_step_moved,
    in_nested_step_after_moving,
    in_step_after_moving,
)


def test_marked_snapshot_is_moved_in_its_step():
    # given
    tag = Tag.stub()
    # when
    moved = in_step_after_moving((tag,), lambda: (in_step(), is_moved(tag)))
    # then
    assert moved == (True, True)


def test_an_equal_snapshot_is_not_moved():
    # given
    tag = Tag.stub(label="a")
    twin = Tag.stub(id=tag.id, label="a")
    # when
    moved = in_step_after_moving((tag,), lambda: is_moved(twin))
    # then
    assert not moved


def test_a_nested_step_sees_the_marks_of_the_step_that_runs_it():
    # given
    tag = Tag.stub()
    # when
    moved = in_nested_step_after_moving((tag,), lambda: is_moved(tag))
    # then
    assert moved


@pytest.mark.parametrize("run", [after_a_nested_step_moved, after_a_failing_step_moved])
def test_marks_are_gone_when_their_step_ends(run):
    # given
    tag = Tag.stub()
    # when
    moved = run((tag,), lambda: is_moved(tag))
    # then
    assert not moved


def test_another_context_does_not_see_the_marks():
    # given
    tag = Tag.stub()
    # when
    moved = in_step_after_moving((tag,), lambda: Context().run(is_moved, tag))
    # then
    assert not moved


def test_a_second_chain_of_the_step_keeps_the_marks_of_the_first():
    # given
    first, second = Tag.stub(), Tag.stub()
    # when
    moved = in_step_after_moving(
        (first,), lambda: (mark_moved((second,)), is_moved(first), is_moved(second))
    )
    # then
    assert moved == (None, True, True)


def test_a_step_without_marks_is_a_step():
    # when
    states = in_step(), in_step_after_moving((), in_step), in_step()
    # then
    assert states == (False, True, False)


def test_marking_outside_a_step_is_a_programming_error():
    # when / then
    with pytest.raises(RuntimeError, match="needs a running step"):
        mark_moved((Tag.stub(),))
