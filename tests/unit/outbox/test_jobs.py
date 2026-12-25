"""How a worker keeps its slots busy (#32, ADR-0021)."""

import pytest

from platina import ConsumerStopped, DatabaseError
from platina.core.engine.jobs import Taken
from platina.core.engine.passes import Pass
from tests.support.consuming import Script
from tests.support.jobs import Desk

STOPPED = Pass("stopped", error=ConsumerStopped("a copy"))
AWAY = Taken(error=DatabaseError("away", sqlstate="57P01"))


@pytest.mark.parametrize(("slots", "most"), [(1, 1), (3, 3), (50, 7)])
def test_no_more_jobs_run_at_a_time_than_there_are_slots(slots, most):
    # given
    desk = Desk(7, seconds=0.01)
    # when
    ended = desk.run(slots)
    # then
    assert (desk.finished, desk.most) == (7, most)
    assert ended.sqlstate == "42P01"


def test_only_the_free_slots_are_asked_for():
    # given
    desk = Desk(2, 0, seconds=0.05)
    # when
    desk.run(5)
    # then
    assert desk.asked[:2] == [5, 3]


def test_a_take_that_fails_for_a_moment_is_repeated():
    # given
    desk = Desk(AWAY, AWAY, 2)
    # when
    desk.run(5)
    # then
    assert desk.finished == 2


def test_a_handler_that_stops_finishes_the_jobs_it_has():
    # given
    read = Script(Pass("applied", 2, more=True), Pass("idle"), STOPPED)
    desk = Desk(2, 0, 0, seconds=0.05)
    # when
    ended = desk.run(5, read)
    # then
    assert ended is STOPPED.error
    assert (desk.finished, read.left) == (2, 0)


def test_a_worker_looks_again_at_once_after_jobs_were_put_aside():
    # given: a poll that the test would not outlast
    desk = Desk(Taken(more=True), Taken(more=True), 1)
    # when
    desk.run(1, poll=60)
    # then
    assert desk.finished == 1
