"""Idempotency keys through ``App`` on PostgreSQL (#22, design 4.6)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from platina import IdempotencyKeyReuse, UsageError
from platina.cli import main
from platina.migrate import apply_internal_schema, expire_runs
from platina.sql.dialects.postgresql.internal import expire_automatic, expire_keys
from tests.market.models import Transfer
from tests.market.usecases import InsufficientFunds
from tests.support.internal import role
from tests.support.market import moving, round_trips

both = pytest.mark.parametrize("variant", ["run", "run_sync"])
MONTH = timedelta(days=30)


@both
def test_a_repeated_request_runs_once_and_gets_the_first_result(market, variant):
    # given
    first = market.run(variant, moving(30), idempotency_key="request-1")
    # when
    second = market.run(variant, moving(30), idempotency_key="request-1")
    # then
    assert market.balances() == [70, 30, 0]
    assert (first.already_done, second.already_done) == (False, True)
    assert (first.run_id, second.run_id) == ("request-1", "request-1")
    assert second.token.xid == first.token.xid
    assert second.token.lsn is not None


def test_a_repeated_request_does_not_meet_the_changed_state(market):
    # given: the whole balance is gone, so the use case would refuse the second one
    market.run("run", moving(100), idempotency_key="request-1")
    # when
    again = market.run("run", moving(100), idempotency_key="request-1")
    # then
    assert again.already_done
    assert market.balances() == [0, 100, 0]


def test_requests_with_one_key_at_the_same_time_run_once(market):
    # when: a double click, eight times
    results = market.in_threads([moving(10)] * 8, idempotency_key="click")
    # then
    assert sorted(market.done_before(results)) == [False] + [True] * 7
    assert market.balances() == [90, 10, 0]
    assert market.claims() == 1


def test_the_longest_key_is_stored_whole(market):
    # given
    market.run("run", moving(10), idempotency_key="\U0001f4b0" * 255)
    # when
    again = market.run("run", moving(10), idempotency_key="\U0001f4b0" * 255)
    # then
    assert again.already_done
    assert market.balances() == [90, 10, 0]


def test_a_role_with_the_grants_repeats_a_request_and_expires_runs(market):
    # given
    market.aged_runs(automatic=2, keys=1, jobs=0)
    # when
    with role(market.dsn) as (name, dsn):
        apply_internal_schema(market.dsn, grant_to=name)
        app = market.connected_as(dsn)
        first = app.run("run", moving(1), idempotency_key="request-1")
        again = app.run("run", moving(1), idempotency_key="request-1")
        removed = expire_runs(dsn, older_than=MONTH)
    # then
    assert market.done_before([first, again]) == [False, True]
    assert removed == 3


def test_a_key_with_other_arguments_is_refused(market):
    # given
    market.run("run", moving(30), idempotency_key="request-1")
    # when / then
    with pytest.raises(IdempotencyKeyReuse):
        market.run("run", moving(31), idempotency_key="request-1")
    assert market.balances() == [70, 30, 0]


def test_a_request_that_failed_can_be_repeated_with_its_key(market):
    # given
    with pytest.raises(InsufficientFunds):
        market.run("run", moving(101), idempotency_key="request-1")
    market.execute("UPDATE accounts SET balance_amount = 500")
    # when
    result = market.run("run", moving(101), idempotency_key="request-1")
    # then
    assert not result.already_done
    assert market.columns(Transfer, "amount_amount") == [(Decimal(101),)]


def test_the_stored_result_is_never_read_in_the_run_s_own_transaction(market):
    # given
    market.run("run", moving(1), idempotency_key="request-1")
    # when
    with round_trips() as sent:
        market.run("run", moving(1), idempotency_key="request-1")
    # then
    claiming, rolling_back, reading, position = sent
    assert "run_result" not in str(claiming)
    assert rolling_back == ["ROLLBACK"]
    assert reading[0] == "BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY"
    assert len(position) == 1


# --------------------------------------------------------------------------- expiry


def test_old_runs_are_removed_and_recent_ones_and_jobs_stay(market):
    # given
    market.aged_runs(automatic=25_000, keys=12_000, jobs=3)
    market.run("run", moving(1), idempotency_key="recent")
    market.run("run", moving(1))
    # when
    removed = expire_runs(market.dsn, older_than=MONTH)
    # then
    assert removed == 37_000
    assert market.claims() == 2 + 3
    assert market.results() == ["key:recent"]


@pytest.mark.parametrize(("days", "removed"), [(41, 0), (39, 3), (timedelta.max.days, 0)])
def test_only_runs_older_than_the_given_age_are_removed(market, days, removed):
    # given: runs of 40 days ago
    market.aged_runs(automatic=2, keys=1, jobs=0)
    # when / then
    assert expire_runs(market.dsn, older_than=timedelta(days=days)) == removed


@pytest.mark.parametrize("expire", [expire_automatic, expire_keys])
def test_a_cleanup_is_not_serializable_whatever_the_database_says(expire):
    # given
    expiry = expire(datetime.now(UTC))
    # when
    begin, _, _ = expiry.batch(expiry.start)
    # then: a SERIALIZABLE delete would conflict with every run (design 8.3)
    assert begin.sql == "BEGIN ISOLATION LEVEL READ COMMITTED"


@pytest.mark.parametrize("expire", [expire_automatic, expire_keys])
def test_a_batch_does_not_read_the_whole_table(market, expire):
    # given: enough rows that reading them all is the worse plan
    market.aged_runs(automatic=60_000, keys=60_000, jobs=0)
    expiry = expire(datetime.now(UTC) - MONTH)
    _, delete, _ = expiry.batch(expiry.start)
    # when / then
    assert market.tables_read_whole(delete) == []


def test_a_key_that_expired_runs_again(market):
    # given
    market.run("run", moving(10), idempotency_key="request-1")
    market.execute("UPDATE platina_internal.run_result SET stored_at = now() - interval '31 days'")
    expire_runs(market.dsn, older_than=MONTH)
    # when
    result = market.run("run", moving(10), idempotency_key="request-1")
    # then
    assert not result.already_done
    assert market.balances() == [80, 20, 0]


def test_run_ids_are_kept_for_at_least_a_day(market):
    # given
    assert expire_runs(market.dsn, older_than=timedelta(days=1)) == 0
    # when / then
    with pytest.raises(UsageError, match="at least a day"):
        expire_runs(market.dsn, older_than=timedelta(hours=23))


@pytest.mark.parametrize(("days", "removed"), [("30", 3), ("41", 0), ("99999999999", 0)])
def test_the_command_says_how_many_runs_it_removed(market, capsys, days, removed):
    # given
    market.aged_runs(automatic=2, keys=1, jobs=0)
    # when
    status = main(["expire-runs", "--dsn", market.dsn, "--days", days])
    # then
    said = f"removed {removed} run(s) older than {days} day(s)\n"
    assert (status, capsys.readouterr().out) == (0, said)


@pytest.mark.parametrize("days", ["0", "-3"])
def test_the_command_keeps_the_runs_of_the_last_day(market, capsys, days):
    # when
    status = main(["expire-runs", "--dsn", market.dsn, "--days", days])
    # then
    assert status != 0
    assert "at least a day" in capsys.readouterr().err
