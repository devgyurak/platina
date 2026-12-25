"""The engine on real PostgreSQL (#17): its transaction statements, and rows as snapshots."""

from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest

from platina.core.engine.run import RunId
from platina.core.errors import RunTimeout, UniqueViolation
from platina.core.plan.options import REPEATABLE_READ
from tests.support.commits import key
from tests.support.database import execute, fetch_plain
from tests.support.engine_runs import (
    claims,
    run_on,
    side_by_side,
    stored_counts,
    with_orders,
    with_tables,
)
from tests.support.replay import (
    BUDGETED,
    CALLER,
    JOB,
    RUN,
    SETTINGS,
    load_only,
    numbers_of,
    pay,
    tick,
    tock,
)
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


def test_the_rows_of_a_row_set_arrive_by_key_with_their_relations(driver, database_dsn):
    # given: rows stored in another order
    given = load_only(
        "order: Order, some: Annotated[Sequence[Item], "
        "Load.after(matching).load(Item.allocations)] = INJECTED, "
        "none: Annotated[Sequence[Item], Load.after(nothing)] = INJECTED, now: Now = INJECTED",
        "order=Order.ref(key(11))",
        [],
        before="def matching(order: Order, now: Now) -> RowSet[Item]:\n"
        "    return Item.where(Item.order_id == order.id, Item.count >= order.count,\n"
        "        Item.created_at <= now)\n"
        "def nothing(order: Order) -> RowSet[Item]:\n"
        "    return Item.where(Item.count.in_(*[]))\n",
        names="some, none",
    )
    # when
    run_on(driver, with_tables(database_dsn, given).engine())
    # then
    ((some, none),) = given.calls
    assert (numbers_of(some), none) == ([22, 23], ())
    assert numbers_of(some[0].allocations) == [32, 31]


@pytest.mark.parametrize("settings", [SETTINGS, BUDGETED])
@pytest.mark.parametrize("run_id", [RUN, CALLER])
def test_the_keys_the_database_made_and_the_returned_value_come_back(
    driver, database_dsn, run_id, settings
):
    # given
    given = with_tables(database_dsn, tick())
    # when
    first = run_on(driver, given.engine(run_id, settings), settings.budget)
    # then
    made = first.created(given.module.Tick)
    assert fetch_plain(database_dsn, "SELECT array_agg(id ORDER BY id) FROM ticks") == [
        (sorted(made),)
    ]
    assert first.value == {"order": key(11), "ticks": 2}


def test_a_repeated_request_gets_the_keys_and_the_value_of_the_first(driver, database_dsn):
    # given
    given = with_tables(database_dsn, tick())
    first = run_on(driver, given.engine(CALLER))
    # when
    again = run_on(driver, given.engine(CALLER))
    # then
    assert again.already_done
    assert again.value == first.value
    assert again.created(given.module.Tick) == first.created(given.module.Tick)


def test_a_repeated_request_knows_the_keys_of_each_entity(driver, database_dsn):
    # given
    given = with_tables(database_dsn, tock())
    execute(database_dsn, "ALTER TABLE tocks ALTER id RESTART WITH 70")
    first = run_on(driver, given.engine(CALLER))
    # when
    again = run_on(driver, given.engine(CALLER))
    # then
    assert (again.created(given.module.Tick), again.created(given.module.Tock)) == ((1,), (70, 71))
    assert first.created_keys == again.created_keys


def test_a_trigger_that_skips_every_row_leaves_no_key(driver, database_dsn):
    # given
    given = with_tables(database_dsn, tick())
    execute(
        database_dsn,
        "CREATE FUNCTION skip() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NULL; END'",
        "CREATE TRIGGER skip BEFORE INSERT ON ticks FOR EACH ROW EXECUTE FUNCTION skip()",
    )
    # when
    first = run_on(driver, given.engine(CALLER))
    again = run_on(driver, given.engine(CALLER))
    # then
    assert (first.created(given.module.Tick), again.created(given.module.Tick)) == ((), ())
