"""The run options of ``@usecase`` (#94; design 4.6, 8.3; ADR-0008)."""

from datetime import timedelta

import pytest

from platina import REPEATABLE_READ, SERIALIZABLE, Isolation, Retry, UsageError, usecase
from platina.core.plan.options import RunOptions
from tests.support.usecases import coroutine, fill, takes_args, untyped

FUNCTION = fill.__platina_function__


def test_an_option_that_is_not_given_is_left_to_the_app():
    # when
    options = usecase(FUNCTION).__platina_options__
    # then
    assert options == RunOptions(isolation=None, retry=None, timeout=None)


def test_the_options_are_kept_as_given():
    # given
    retry = Retry(max_attempts=2, on_unique=True)
    # when
    declared = usecase(isolation=REPEATABLE_READ, retry=retry, timeout="2s")(FUNCTION)
    # then
    assert declared.__platina_options__ == RunOptions(REPEATABLE_READ, retry, timedelta(seconds=2))


def test_the_isolation_levels_are_the_two_a_command_may_use():
    # when
    levels = Isolation.__members__
    # then
    assert levels == {"SERIALIZABLE": SERIALIZABLE, "REPEATABLE_READ": REPEATABLE_READ}
    assert (SERIALIZABLE.value, REPEATABLE_READ.value) == ("SERIALIZABLE", "REPEATABLE READ")


def test_retry_has_the_defaults_of_the_design():
    # when
    retry = Retry()
    # then
    assert retry == Retry(max_attempts=4, on_unique=False, base_ms=10, cap_ms=200)


@pytest.mark.parametrize(
    ("text", "milliseconds"),
    [
        ("2s", 2000),
        ("500ms", 500),
        ("1.5min", 90_000),
        ("1ms", 1),
        ("0.25s", 250),
        ("2h", 7_200_000),
    ],
)
def test_a_timeout_is_a_number_and_a_unit(text, milliseconds):
    # when
    options = usecase(timeout=text)(FUNCTION).__platina_options__
    # then
    assert options.timeout == timedelta(milliseconds=milliseconds)


@pytest.mark.parametrize(
    "timeout",
    ["2", "s", "2 s", "-1s", "0s", "0.5ms", "2d", "2s\n", "٢s", "9" * 400 + "s", "", 2, 2.0, True],
    ids=repr,
)
def test_a_timeout_that_is_not_a_duration_is_refused(timeout):
    # when
    with pytest.raises(UsageError, match="is not a duration") as raised:
        usecase(timeout=timeout)
    # then
    assert 'timeout="2s"' in str(raised.value)


@pytest.mark.parametrize("level", ["SERIALIZABLE", "READ COMMITTED", 1])
def test_an_isolation_that_is_not_a_level_is_refused(level):
    # when / then
    with pytest.raises(UsageError, match="is not an isolation level"):
        usecase(isolation=level)


def test_a_retry_that_is_not_a_retry_is_refused():
    # when / then
    with pytest.raises(UsageError, match="retry=3 is not a Retry"):
        usecase(retry=untyped(3))


@pytest.mark.parametrize(
    "arguments",
    [
        {"max_attempts": 0},
        {"max_attempts": True},
        {"max_attempts": 2.0},
        {"base_ms": -1},
        {"cap_ms": -1},
    ],
    ids=str,
)
def test_a_retry_with_a_number_out_of_range_is_refused(arguments):
    # when / then
    with pytest.raises(UsageError, match="is not an int of at least"):
        Retry(**arguments)


def test_a_retry_that_starts_above_its_cap_is_refused():
    # when / then
    with pytest.raises(UsageError, match=r"Retry\(base_ms=500, cap_ms=200\) starts above its cap"):
        Retry(base_ms=500)


@pytest.mark.parametrize("length", [0, 5])
def test_a_retry_may_wait_the_same_length_every_time(length):
    # when
    retry = Retry(base_ms=length, cap_ms=length)
    # then
    assert (retry.base_ms, retry.cap_ms) == (length, length)


def test_a_retry_cannot_be_changed():
    # when / then
    with pytest.raises(AttributeError):
        untyped(Retry()).max_attempts = 9


def test_a_retry_with_an_on_unique_that_is_no_bool_is_refused():
    # when / then
    with pytest.raises(UsageError, match="on_unique=1"):
        Retry(on_unique=untyped(1))


@pytest.mark.parametrize("function", [coroutine, takes_args])
def test_the_options_form_checks_the_function_too(function):
    # when / then
    with pytest.raises(UsageError, match="@usecase"):
        usecase(timeout="1s")(function)
