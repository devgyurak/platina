"""``platina jobs``, ``platina expire-jobs`` and the worker's handlers on a project (#32)."""

import pytest

from tests.support.consumed_shop import told_to_end, working
from tests.support.jobs_shop import APPROVE, JOBS_SHOP, asked, jobs_say, notes, numbers, until_noted
from tests.support.migrations import create_declared, platina, write_project


@pytest.fixture
def shop(tmp_path, database_dsn):
    """The project, and a database with its tables."""
    write_project(tmp_path, JOBS_SHOP)
    create_declared(JOBS_SHOP, database_dsn)
    return tmp_path


def test_the_worker_calls_the_handlers_and_a_dead_job_is_decided_about(shop, database_dsn):
    # given
    asked(database_dsn, "good", "bad", "good", "bad")
    # when
    with working(shop, database_dsn) as process:
        until_noted(database_dsn, 2)
        ended = told_to_end(process)
    said = jobs_say(
        shop,
        database_dsn,
        ["jobs", "dead"],
        ["jobs", "skip", "2", "--reason", "not ours"],
        ["jobs", "retry", "4", "--reason", "corrected"],
        ["jobs", "list"],
        ["expire-jobs", "--days", "1"],
        ["consumers", "skip", APPROVE],
    )
    # then
    assert ended == (0, "the worker has ended\n")
    assert notes(database_dsn) == ["good", "good"]
    assert numbers(said[0]) == ["2", "4"]
    assert said[0].count("after 1 failure(s), ") == said[0].count("Refused: bad") == 2
    assert said[1:3] == ["job 2 is skipped\n", "job 4 is tried again\n"]
    assert said[3].startswith(f"{APPROVE}: 1 waiting, the oldest ")
    assert said[4] == "removed 0 job(s) done more than 1 day(s) ago\n"
    assert said[5] == f"{APPROVE} begins after the events of now\n"


def test_nothing_to_decide(shop, database_dsn):
    # when
    said = jobs_say(shop, database_dsn, ["jobs", "list"], ["jobs", "dead"])
    # then
    assert said == ["every job is done\n", "no job is dead\n"]


@pytest.mark.parametrize(
    ("command", "message"),
    [
        (["jobs", "retry", "9", "--reason", "x"], "there is no dead job 9"),
        (["jobs", "skip", "9", "--reason", ""], "job 9 is not skipped without a reason"),
        (["expire-jobs", "--days", "0"], "jobs are kept for at least a day"),
        (["consumers", "skip", "shop.models.other"], "and no handler 'shop.models.other'"),
    ],
)
def test_what_cannot_be_done_is_said(shop, database_dsn, command, message):
    # when
    found = platina(shop, database_dsn, *command)
    # then
    assert (found.returncode, found.stdout) == (1, "")
    assert message in found.stderr
