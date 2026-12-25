"""``RetryLater`` and ``DomainError`` (#32, design 4.10)."""

from datetime import timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from platina import DomainError, RetryLater, UsageError
from platina.core.plan.retrying import HANDLER
from tests.support.jobs import untyped, waits_of


class Parent(DomainError, retry_later=RetryLater(max_attempts=2, within="1min")): ...


class Child(Parent): ...


class Other(Parent, retry_later=RetryLater(max_attempts=9, within="1h")): ...


@given(st.integers(2, 30), st.integers(1, 10_000))
def test_the_waits_double_and_fill_the_time(attempts, minutes):
    # given
    retry = RetryLater(max_attempts=attempts, within=f"{minutes}min")
    # when
    waits = waits_of(retry)
    # then
    assert sum(waits, timedelta(0)) == pytest.approx(retry.length, abs=timedelta(seconds=0.01))
    assert waits == sorted(waits)
    assert retry.wait(attempts, timedelta(0)) is None


def test_one_attempt_is_no_retry():
    # when / then
    assert RetryLater(max_attempts=1, within="1h").wait(1, timedelta(0)) is None


def test_a_handler_begins_again_after_seconds():
    # when
    waits = waits_of(HANDLER)
    # then
    assert waits[0] < timedelta(seconds=6)
    assert waits[-1] > timedelta(hours=11)


@pytest.mark.parametrize(
    ("given_", "message"),
    [
        ({"max_attempts": 0, "within": "1h"}, "max_attempts=0"),
        ({"max_attempts": True, "within": "1h"}, "max_attempts=True"),
        ({"max_attempts": 2, "within": "soon"}, "within='soon'"),
    ],
)
def test_a_wrong_retry_is_refused(given_, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        RetryLater(**given_)


def test_a_class_inherits_its_retry():
    # when / then
    assert Child.__platina_retry__ is Parent.__platina_retry__
    assert Other.__platina_retry__ == RetryLater(max_attempts=9, within="1h")
    assert DomainError.__platina_retry__ is None


def test_a_class_with_another_retry_is_refused():
    # when / then
    with pytest.raises(UsageError, match="Wrong has retry_later='1h'"):
        type("Wrong", (DomainError,), {}, retry_later=untyped("1h"))
