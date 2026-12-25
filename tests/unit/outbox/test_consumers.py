"""When the consumers look at the event log again (#31, ADR-0020)."""

from datetime import timedelta
from functools import partial

import anyio
import pytest

from platina import ConsumerStopped, DatabaseError, RunTimeout
from platina.core.engine.passes import Pass
from platina.outbox import Waiting, follow, keep_up
from platina.outbox.consumers import pause
from tests.support.consuming import Script

POLL = timedelta(milliseconds=1)
SECOND = timedelta(seconds=1)
STOPPED = Pass("stopped", error=ConsumerStopped("at an event"))
FAILED = Pass("failed", error=DatabaseError("gone", sqlstate="08006"))


@pytest.mark.parametrize(
    ("ended", "failures", "seconds"),
    [
        (Pass("applied", more=True), 0, 0),
        (Pass("applied"), 0, 1),
        (Pass("idle"), 0, 1),
        (Pass("moved", more=True), 0, 1),
        (FAILED, 1, 2),
        (FAILED, 4, 16),
        (FAILED, 5000, 30),
    ],
)
def test_the_wait_after_a_pass(ended, failures, seconds):
    # when / then
    assert pause(ended, failures, SECOND) == timedelta(seconds=seconds)


def test_a_poll_longer_than_the_longest_backoff_stays():
    # when / then
    assert pause(FAILED, 3, timedelta(minutes=5)) == timedelta(minutes=5)


def test_a_consumer_that_stops_leaves_the_others_at_work():
    # given
    stopping = Script(Pass("applied"), STOPPED)
    failing = Script(FAILED, FAILED, Pass("idle"), Pass("applied"), STOPPED)
    # when
    with pytest.raises(ConsumerStopped) as raised:
        anyio.run(keep_up, [partial(follow, stopping, POLL), partial(follow, failing, POLL)])
    # then
    assert raised.value is STOPPED.error
    assert (stopping.left, failing.left) == (0, 0)


@pytest.mark.parametrize(
    ("ended", "expected"),
    [
        (Pass("idle"), True),
        (Pass("applied", 3), True),
        (Pass("applied", 3, more=True), False),
        (Pass("idle", held=SECOND), False),
        (Pass("moved"), False),
    ],
)
def test_a_consumer_is_at_the_end_when_nothing_is_left_and_nothing_waits(ended, expected):
    # when / then
    assert Waiting(SECOND).ends("shop.daily", ended) is expected


@pytest.mark.parametrize("ended", [STOPPED, FAILED])
def test_waiting_raises_what_ended_a_pass(ended):
    # when / then
    with pytest.raises(type(ended.error)):
        Waiting(SECOND).ends("shop.daily", ended)


def test_waiting_ends_with_its_budget_and_says_what_it_waited_for():
    # when / then
    with pytest.raises(RunTimeout, match=r"shop.daily has not .* 0s: a transaction that began"):
        Waiting(timedelta(0)).ends("shop.daily", Pass("idle", held=SECOND))
