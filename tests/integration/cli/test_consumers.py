"""``platina work`` and ``platina consumers`` on a project (#31, ADR-0020)."""

import pytest

from tests.support.consumed_shop import (
    SHOP,
    VIEWS,
    consumers_say,
    failed,
    saw,
    told_to_end,
    until_views,
    views,
    working,
)
from tests.support.migrations import create_declared, platina, write_project


@pytest.fixture
def shop(tmp_path, database_dsn):
    """The project, and a database with its tables."""
    write_project(tmp_path, SHOP)
    create_declared(SHOP, database_dsn)
    return tmp_path


def test_the_worker_runs_until_it_is_told_to_end(shop, database_dsn):
    # given
    saw(database_dsn)
    # when
    with working(shop, database_dsn) as process:
        until_views(database_dsn, 1)
        saw(database_dsn)
        until_views(database_dsn, 2)
        found = told_to_end(process)
    # then
    assert found == (0, "the worker has ended\n")


def test_the_worker_fails_when_every_consumer_has_stopped(shop, database_dsn):
    # given
    saw(database_dsn, "{}")
    # when
    with working(shop, database_dsn) as process:
        status, said = failed(process)
    # then
    assert status == 1
    assert f"the projection {VIEWS} stopped: it cannot apply an event" in said


def test_the_consumers_are_listed_skipped_and_forgotten(shop, database_dsn):
    # given
    saw(database_dsn)
    # when
    said = consumers_say(
        shop, database_dsn, "list", f"skip {VIEWS}", "list", f"forget {VIEWS}", "list"
    )
    # then
    assert said == [
        "no consumer has begun\n",
        f"{VIEWS} begins after the events of now\n",
        f"{VIEWS}: 0 event(s) to go\n",
        f"removed the consumer {VIEWS}\n",
        "no consumer has begun\n",
    ]
    assert views(database_dsn) == []


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("skip", "the app has no async projection and no handler 'shop.models.other'"),
        ("forget", "the database has no consumer 'shop.models.other'"),
    ],
)
def test_a_name_that_is_not_there_is_refused(shop, database_dsn, command, message):
    # when
    found = platina(shop, database_dsn, "consumers", command, "shop.models.other")
    # then
    assert (found.returncode, found.stdout) == (1, "")
    assert message in found.stderr
