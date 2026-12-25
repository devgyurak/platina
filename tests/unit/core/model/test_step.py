"""``@step`` and the direct call (design 4.6; ADR-0002 Decision 3, ADR-0010)."""

import inspect

import pytest

from platina import Changes, StepResult, UsageError, emit, insert, step
from platina.core.snapshot.ids import active_source, installed, is_fallback_id
from tests.support.changes import Cart, CartChanged, Line, cart_with, new_cart, new_line, shown
from tests.support.ids import source_of
from tests.support.steps import (
    NOT_FUNCTIONS,
    SUSPENDING,
    add_line,
    builds_in_a_helper,
    call_with_moved_cart,
    forgets_line,
    nested_forgets_line,
    returns,
)

KEY = Cart.stub().id


def test_a_direct_call_gives_the_changes():
    # given
    cart = cart_with()
    # when
    result = add_line(cart, count=3)
    # then
    assert isinstance(result, StepResult)
    assert shown(result) == ["update Cart", "  add Line count=3"]


def test_a_step_keeps_the_functions_name_document_and_signature():
    # when
    parameters = list(inspect.signature(add_line).parameters)
    # then
    assert (add_line.__name__, add_line.__doc__) == ("add_line", "Add a line.")
    assert parameters == ["cart", "count", "ids"]
    assert repr(add_line) == "<step add_line>"


def test_the_events_of_a_result_equal_a_list():
    # given
    event = CartChanged(cart_id=KEY, number=1)
    # when
    result = returns(emit(event))
    # then
    assert result.events == [event]


def test_a_direct_call_uses_the_fallback_ids_and_removes_them():
    # given
    ids = []
    # when
    add_line(cart_with(), count=1, ids=ids)
    # then
    assert is_fallback_id(ids[0])
    assert active_source() is None


def test_a_call_keeps_an_active_source():
    # given
    ids = []
    # when
    with installed(source_of(KEY)):
        add_line(cart_with(), count=1, ids=ids)
    # then
    assert ids == [KEY]


@pytest.mark.parametrize(
    ("returned", "hint"),
    [
        (None, "`Changes()` changes nothing"),
        (StepResult(Changes()), "return `c.changes`"),
        (1, "return the changes"),
    ],
)
def test_a_step_that_does_not_return_changes_is_refused(returned, hint):
    # when
    with pytest.raises(UsageError, match="not Changes") as raised:
        returns(returned)
    # then
    assert hint in raised.value.hint


def test_an_entity_that_is_built_and_not_inserted_is_refused_with_its_line():
    # when
    with pytest.raises(UsageError, match="built a Line and did not insert it") as raised:
        forgets_line(cart_with())
    # then
    assert "tests/support/steps.py" in str(raised.value)
    assert "(forgets_line)" in str(raised.value)
    assert raised.value.entity is Line


def test_a_nested_step_answers_for_its_own_entities():
    # when / then
    with pytest.raises(UsageError, match=r"forgets_line\(...\) built a Line"):
        nested_forgets_line(cart_with())


def test_an_entity_built_in_a_helper_and_inserted_by_the_step_is_accepted():
    # when
    result = builds_in_a_helper(cart_with())
    # then
    assert shown(result) == ["update Cart", "  add Line count=1"]


def test_the_marks_of_a_chain_end_with_the_step():
    # given
    cart = cart_with(count=3)
    # when
    call_with_moved_cart(cart)
    # then
    assert cart.count == 3


@pytest.mark.parametrize("function", SUSPENDING, ids=lambda f: f.__name__)
def test_step_refuses_a_function_that_suspends(function):
    # when / then
    with pytest.raises(UsageError, match="is not a plain function"):
        step(function)


@pytest.mark.parametrize("thing", NOT_FUNCTIONS, ids=repr)
def test_step_refuses_what_is_not_a_function(thing):
    # when / then
    with pytest.raises(UsageError, match="decorates a function"):
        step(thing)


def test_insert_in_a_step_accounts_for_a_new_root_and_its_children():
    # when
    result = returns(insert(new_cart(), Cart.lines.add(new_line())))
    # then
    assert shown(result) == ["insert Cart", "  add Line count=1"]
