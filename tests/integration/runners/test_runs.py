"""Whole runs through both runners on real PostgreSQL (#19): commits, cancellation, lost
connections."""

import psycopg
import pytest

from tests.support.commits import key
from tests.support.database import terminate_backend
from tests.support.engine_runs import claims, with_tables
from tests.support.real_runs import blocked_backend, cancel, noted, run_real, running
from tests.support.replay import pay
from tests.support.schema import stored

both = pytest.mark.parametrize("variant", ["sync", "async"])


def count_of(dsn, given):
    return stored(dsn, given.entities)[given.module.Order][key(11)]["count"]


@both
def test_a_run_commits(database_dsn, variant):
    # given
    given = with_tables(database_dsn, pay())
    # when
    result = run_real(variant, database_dsn, given.engine())
    # then
    assert result.run_id == "run-1"
    assert count_of(database_dsn, given) == 4


def test_a_run_cancelled_while_it_loads_writes_nothing(database_dsn):
    # given
    given = with_tables(database_dsn, pay())
    # when
    with psycopg.connect(database_dsn) as other:
        other.execute("LOCK TABLE orders IN ACCESS EXCLUSIVE MODE")
        with running("async", database_dsn, given.engine()) as run:
            blocked_backend(database_dsn)
            cancelled = cancel(run)
        other.rollback()
    # then
    assert cancelled
    assert count_of(database_dsn, given) == 3
    assert claims(database_dsn) == []


def test_a_run_cancelled_while_it_commits_commits_first(database_dsn):
    # given
    given, results = with_tables(database_dsn, pay()), []
    # when
    with psycopg.connect(database_dsn) as other:
        other.execute("UPDATE orders SET count = 9")
        with running("async", database_dsn, noted(given.engine(), results)) as run:
            blocked_backend(database_dsn)
            cancelled = cancel(run)
            other.rollback()
    # then: the engine got the reply of the commit, so nobody cut it off
    assert cancelled
    (result,) = results
    assert result.run_id == "run-1"
    assert count_of(database_dsn, given) == 4
    assert claims(database_dsn) == ["run-1"]


@both
def test_a_connection_lost_during_the_commit_is_resolved_and_run_again(database_dsn, variant):
    # given
    given = with_tables(database_dsn, pay())
    # when
    with psycopg.connect(database_dsn) as other:
        other.execute("UPDATE orders SET count = 9")
        with running(variant, database_dsn, given.engine()) as run:
            terminate_backend(database_dsn, blocked_backend(database_dsn))
            other.rollback()
            result = run.result(timeout=30)
    # then
    assert result.run_id == "run-1"
    assert count_of(database_dsn, given) == 4
    assert len(given.calls) == 2
    assert claims(database_dsn) == ["run-1"]
