"""The engine on real PostgreSQL (#17): its transaction statements, and rows as snapshots."""

from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest

from platina.core.engine.run import RunId
from platina.core.errors import RunTimeout, UniqueViolation
from platina.core.plan.options import REPEATABLE_READ
from tests.support.commits import key
from tests.support.engine_runs import (
    claims,
    run_on,
    side_by_side,
    stored_counts,
    with_orders,
    with_tables,
)
from tests.support.replay import BUDGETED, JOB, SETTINGS, load_only, numbers_of, pay
from tests.support.schema import stored

SHORT = timedelta(seconds=1)


@pytest.mark.parametrize(
    "settings", [SETTINGS, BUDGETED, replace(SETTINGS, isolation=REPEATABLE_READ)]
)
def test_a_run_writes_its_changes_and_its_id_in_one_transaction(driver, database_dsn, settings):
    # given
    given = with_tables(database_dsn, pay())
    # when
    result = run_on(driver, given.engine(settings=settings), settings.budget)
    # then
    rows = stored(database_dsn, given.entities)
    assert rows[given.module.Order][key(11)]["count"] == 4
    assert rows[given.module.Item][key(1001)]["order_id"] == key(11)
    assert claims(database_dsn) == ["run-1"]
    assert int(result.token.xid or 0) > 0
    assert "/" in (result.token.lsn or "")


def test_a_run_that_fails_writes_nothing(driver, database_dsn):
    # given
    given = with_tables(database_dsn, pay())
    run_on(driver, given.engine())
    # when: the same new ID again, under another run ID
    with pytest.raises(UniqueViolation):
        run_on(driver, given.engine(RunId("run-2")))
    # then
    assert stored(database_dsn, given.entities)[given.module.Order][key(11)]["count"] == 4
    assert claims(database_dsn) == ["run-1"]


def test_a_job_runs_once(driver, database_dsn):
    # given
    given = with_tables(database_dsn, pay())
    first = run_on(driver, given.engine(JOB))
    # when
    second = run_on(driver, given.engine(JOB))
    # then
    assert (first.already_done, second.already_done) == (False, True)
    assert len(given.calls) == 1
    assert second.token.lsn is not None


def test_runs_that_have_nothing_to_do_with_each_other_never_conflict(database_dsn):
    # given: every run may be tried once, so that a serialization failure is an error
    given = with_orders(database_dsn, "order: Order", rows=2_000)
    # when: 8 threads, a run for each order, every other one with an idempotency key
    ended = side_by_side(database_dsn, given, runs=800, threads=8)
    # then
    assert ended == []
    assert len(claims(database_dsn)) == 800
    assert stored_counts(database_dsn) == [(3, 1_200), (4, 800)]


def test_a_locked_row_ends_the_run_at_its_budget(driver, database_dsn):
    # given
    given = with_tables(database_dsn, pay())
    settings = replace(SETTINGS, budget=SHORT)
    # when
    with psycopg.connect(database_dsn) as other:
        other.execute("UPDATE orders SET count = 9")
        with pytest.raises(RunTimeout) as raised:
            run_on(driver, given.engine(settings=settings), SHORT)
        other.rollback()
    # then
    assert (raised.value.stage, raised.value.sqlstate) == ("commit", "57014")
    assert claims(database_dsn) == []


def test_loaded_rows_arrive_as_snapshots(driver, database_dsn):
    # given
    given = load_only(
        "order: Annotated[Order, Load(Order.items.load(Item.allocations), Order.user)], "
        "wallet: Annotated[Wallet | None, Load.when("
        "Order.count > 2, match=Wallet.user_id == Order.user_id)] = INJECTED, "
        "again: Annotated[Sequence[Item], Load.after(two)] = INJECTED",
        "order=Order.ref(key(11))",
        [],
        before="def two(order: Order) -> list[Item]:\n"
        "    return [Item.ref(key(23)), Item.ref(key(21))]\n",
        names="order, wallet, again",
    )
    # when
    run_on(driver, with_tables(database_dsn, given).engine())
    # then
    ((order, wallet, again),) = given.calls
    assert (order.count, order.price.amount, order.user.id) == (3, 10, key(1))
    assert numbers_of(order.items) == [21, 22, 23]
    assert numbers_of(order.items[1].allocations) == [32, 31]
    assert wallet.id == key(41)
    assert numbers_of(again) == [23, 21]
