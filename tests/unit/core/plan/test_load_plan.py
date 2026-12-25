"""The number of load stages is the depth of the declarations (#14, design 11.3)."""

import pytest
from hypothesis import given

from platina.core.plan.load_plan import stage_numbers
from tests.support.loads import Dependencies, cycle_of, dependencies, stages_run


@given(loads=dependencies())
def test_every_load_runs_in_the_first_stage_that_has_its_inputs(loads: Dependencies):
    # when
    numbers = stage_numbers(loads.folded, loads.after)
    # then
    assert numbers == stages_run(loads)


def test_a_function_without_loaded_arguments_runs_in_stage_two():
    # when
    numbers = stage_numbers({}, {"hold": (), "seat": ("user_id",)})
    # then
    assert numbers == {"hold": 2, "seat": 2}


@pytest.mark.parametrize(
    ("folded", "after", "expected"),
    [
        ({}, {"a": ("a",)}, ("a", "a")),
        ({}, {"a": ("b",), "b": ("a",)}, ("a", "b", "a")),
        ({"w": "a"}, {"a": ("w",)}, ("w", "a", "w")),
        ({"o": None}, {"x": ("o", "a"), "a": ("b",), "b": ("a",)}, ("a", "b", "a")),
    ],
    ids=["itself", "two", "through-a-folded-load", "behind-another"],
)
def test_loads_that_wait_for_each_other_are_named(folded, after, expected):
    # when
    cycle = cycle_of(folded, after)
    # then
    assert cycle == expected
