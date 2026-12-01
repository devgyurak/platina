"""``Check``, ``Index`` and ``@invariant`` when they are called (#9 part E3, maintainer 2026-12-01).

``Check(lambda: <predicate>)`` and ``Index(lambda: (<column or ordering>, ...))`` take one
positional lambda; ``invariant(fields=lambda: (<column>, ...))`` returns a decorator that keeps
the method it decorates. None of them calls its lambda: seal does (``test_seal_constraints.py``).
``invariant(fields=...)`` given something not callable (``fields=42``) is a ``UsageError`` from
``invariant(...)`` itself. ``@invariant`` applied to a ``staticmethod``, ``classmethod``,
``property`` or ``cached_property`` object is a ``UsageError`` at decoration whose hint shows the
plain method ``def rule(self) -> bool:``; so is ``@invariant`` applied to what is not a plain
function (a builtin, a ``functools.partial``), to a coroutine, generator or async generator
function (whose result is always true), and to a function already marked (``@invariant`` stacked
twice). On a function outside a class it is no error (an accepted residual gap): the function
keeps its behaviour. ``Check`` and ``Index`` are frozen: assigning their lambda raises
``FrozenInstanceError``. ``Check``, ``Index`` and ``invariant`` are exported from ``platina``
(``tests/unit/test_public_names.py``).
"""

import dataclasses

import pytest

from platina import Check, Index, UsageError, invariant
from tests.support.constraints import descriptor, fresh_callable, fresh_function
from tests.support.operations import untyped


def test_check_does_not_call_its_lambda():
    # when
    check = untyped(Check)(lambda: 1 / 0)
    # then
    assert isinstance(check, Check)


def test_index_does_not_call_its_lambda():
    # when
    index = untyped(Index)(lambda: 1 / 0)
    # then
    assert isinstance(index, Index)


def test_check_is_frozen():
    # given
    check = untyped(Check)(lambda: 1 / 0)
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        check.predicate = lambda: 1 / 0


def test_index_is_frozen():
    # given
    index = untyped(Index)(lambda: 1 / 0)
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        index.columns = lambda: 1 / 0


def test_invariant_does_not_call_its_fields_lambda():
    # when
    decorate = untyped(invariant)(fields=lambda: 1 / 0)
    # then
    assert callable(decorate)


def test_invariant_on_a_function_outside_a_class_keeps_its_behaviour():
    # given
    function = fresh_function()
    # when
    decorated = untyped(invariant)(fields=lambda: ())(function)
    # then
    assert (decorated(4), decorated(3)) == (True, False)


def test_invariant_with_fields_that_are_not_callable_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match="takes a lambda, not an int"):
        untyped(invariant)(fields=42)


@pytest.mark.parametrize(
    "kind",
    [
        "builtin",
        "partial",
        "coroutine-function",
        "generator-function",
        "async-generator-function",
    ],
)
def test_invariant_applied_to_what_is_not_a_plain_function_raises_usage_error(kind):
    # given
    decorate = untyped(invariant)(fields=lambda: ())
    wrapped = fresh_callable(kind)
    # when / then
    with pytest.raises(UsageError):
        decorate(wrapped)


@pytest.mark.parametrize(
    "kind", ["coroutine-function", "generator-function", "async-generator-function"]
)
def test_invariant_applied_to_a_coroutine_or_generator_function_says_its_result_is_always_true(
    kind,
):
    # given
    decorate = untyped(invariant)(fields=lambda: ())
    wrapped = fresh_callable(kind)
    # when / then
    with pytest.raises(UsageError, match="always true"):
        decorate(wrapped)


def test_invariant_applied_twice_raises_usage_error():
    # given
    decorate = untyped(invariant)(fields=lambda: ())
    marked = decorate(fresh_function())
    # when / then
    with pytest.raises(UsageError, match="twice"):
        decorate(marked)


DESCRIPTOR_KINDS = pytest.mark.parametrize(
    "kind", ["staticmethod", "classmethod", "property", "cached_property"]
)


@DESCRIPTOR_KINDS
def test_invariant_applied_to_a_descriptor_object_raises_usage_error(kind):
    # given
    decorate = untyped(invariant)(fields=lambda: ())
    wrapped = descriptor(kind)
    # when / then
    with pytest.raises(UsageError):
        decorate(wrapped)


@DESCRIPTOR_KINDS
def test_invariant_applied_to_a_descriptor_object_says_an_invariant_is_a_method_of_the_instance(
    kind,
):
    # given
    decorate = untyped(invariant)(fields=lambda: ())
    wrapped = descriptor(kind)
    # when / then
    with pytest.raises(UsageError, match=f"applied to a {kind}: an invariant is a method"):
        decorate(wrapped)


@DESCRIPTOR_KINDS
def test_invariant_applied_to_a_descriptor_object_hints_at_a_plain_method(kind):
    # given
    decorate = untyped(invariant)(fields=lambda: ())
    wrapped = descriptor(kind)
    # when / then
    with pytest.raises(UsageError) as raised:
        decorate(wrapped)
    assert "def rule(self)" in str(raised.value.hint)
