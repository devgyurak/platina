"""The compiled statements on real PostgreSQL (#16): what they read, what they write, and that the
commit planner's order holds there as it does in the reference database."""

from typing import Any

import pytest
from hypothesis import HealthCheck, assume, given, settings

from platina.drivers.interface import Completed, SessionSource
from platina.migrate.tables import create_tables
from tests.support.commits import (
    SEALED,
    Badge,
    Case,
    Commit,
    commits,
    key,
    planned_or_none,
)
from tests.support.database import fetch_plain
from tests.support.schema import store, stored
from tests.support.shop_rows import numbers, odd_insert, shop_rows
from tests.support.sql import (
    ODD,
    Counter,
    Odd,
    Shop,
    committed,
    compiled_plan,
    loaded,
    sealed_shop,
)
from tests.support.statements import fault_of


def filled_shop(dsn: str, parameters: str, before: str = "", **given: Any) -> Shop:
    """A shop whose tables hold ``shop_rows``."""
    shop = sealed_shop(parameters, before=before, **given)
    create_tables(dsn, shop.entities)
    store(dsn, shop.entities, shop_rows(shop.module))
    return shop


# --------------------------------------------------------------------------- reads


def test_a_row_and_its_relations_are_read_by_a_finder_column(driver, database_dsn):
    # given
    shop = filled_shop(
        database_dsn,
        "order: Annotated[Order, Load("
        "Order.items.where(Item.count > 3).load(Item.allocations), Order.user.load(User.roles))]",
    )
    # when
    found = loaded(driver, shop, {"order": [("number", 7)]})
    # then
    assert numbers(found["order"]) == [(11, 1)]
    assert numbers(found["order.items"]) == [(22, 11), (23, 11)]
    assert numbers(found["order.items.allocations"]) == [(32, 22), (31, 22)]
    assert numbers(found["order.user"]) == [1]
    assert numbers(found["order.user.roles"]) == [(51, 1)]


@pytest.mark.parametrize(
    ("size", "number", "expected"),
    [("count", 7, [(11, 3)]), ("count", 8, []), ("exists", 7, [11]), ("exists", 8, [])],
)
def test_a_size_says_what_a_parent_has(driver, database_dsn, size, number, expected):
    # given
    shop = filled_shop(database_dsn, f"order: Annotated[Order, Load(Order.items.{size}())]")
    # when
    found = loaded(driver, shop, {"order": [("number", number)]})
    # then
    assert numbers(found["order.items"]) == expected


@pytest.mark.parametrize(
    ("number", "least", "expected"),
    [(7, 2, [(41, 1)]), (7, 3, []), (8, 2, [(None, None)])],
    ids=["found", "condition false", "missing"],
)
def test_a_conditional_row(driver, database_dsn, number, least, expected):
    # given
    shop = filled_shop(
        database_dsn,
        "order: Order, wallet: Annotated[Wallet | None, LOAD] = INJECTED",
        f"LOAD = Load.when(Order.count > {least}, match=Wallet.user_id == Order.user_id)",
    )
    # when
    found = loaded(driver, shop, {"order": [("number", number)]})
    # then
    assert numbers(found["wallet"]) == expected


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        (1, [(0, 51), (1, 52), (2, 53)]),
        (2, [(0, 61), (1, 62), (2, 63), (3, 64)]),
        (3, [(0, 52), (0, 53), (0, 62), (0, 63), (0, 64), (1, 51)]),
    ],
    ids=["a cycle ends", "one step more than allowed", "the fewest steps count"],
)
def test_a_recursive_load(driver, database_dsn, user, expected):
    # given
    shop = filled_shop(
        database_dsn,
        "user: User, roles: Annotated[Sequence[Role], LOAD] = INJECTED",
        "LOAD = Load.recursive(start=User.roles, via=Role.parent, max_depth=2)",
    )
    # when
    found = loaded(driver, shop, {"user": [("id", key(user))]})
    # then
    assert numbers(found["roles"]) == expected


@pytest.mark.parametrize(
    "tables", [{"roles": "walk"}, {"roles": "found"}, {"users": "walk"}, {"users": "found"}]
)
def test_a_recursive_load_reads_tables_named_as_its_queries_are(driver, database_dsn, tables):
    # given: the user is named by a condition, so its table is read inside the query too
    shop = filled_shop(
        database_dsn,
        "order: Order, user: Annotated[User | None, USER] = INJECTED, "
        "roles: Annotated[Sequence[Role], ROLES] = INJECTED",
        "USER = Load.when(Order.count > 0, match=User.id == Order.user_id)\n"
        "ROLES = Load.recursive(start=User.roles, via=Role.parent, max_depth=2)",
        tables=tables,
    )
    # when
    found = loaded(driver, shop, {"order": [("number", 7)]})
    # then
    assert numbers(found["roles"]) == [(0, 51), (1, 52), (2, 53)]


def test_a_list_of_refs(driver, database_dsn):
    # given
    shop = filled_shop(
        database_dsn,
        "order: Order, items: Annotated[Sequence[Item], LOAD] = INJECTED",
        "LOAD = Load.after(items_of).load(Item.allocations)",
    )
    # when
    found = loaded(driver, shop, {"items": [("id", key(22)), ("id", key(99))]}, stage=2)
    # then
    assert numbers(found["items"]) == [(22, 11)]
    assert numbers(found["items.allocations"]) == [(32, 22), (31, 22)]


# --------------------------------------------------------------------------- writes


def test_odd_names_and_mixed_values_are_stored_as_given(driver, database_dsn):
    # given
    create_tables(database_dsn, ODD)
    # when
    reply = committed(driver, odd_insert())
    # then
    assert isinstance(reply, Completed), reply
    assert stored(database_dsn, ODD) == {
        Odd: {
            key(1): {"id": key(1), "select": "a%b", "Select": 1, "ratio": 1.0, "%_width": 2.5},
            key(2): {"id": key(2), "select": '"', "Select": 2**40, "ratio": 0.5, "%_width": 3.0},
        },
        Counter: {1: {"id": 1}},
    }


def test_a_value_longer_than_its_column_is_refused_and_not_cut(driver, database_dsn):
    # given
    create_tables(database_dsn, ODD)
    # when
    reply = committed(driver, odd_insert(select="longer than five"))
    # then
    assert fault_of(reply).sqlstate == "22001"
    assert fetch_plain(database_dsn, "SELECT count(*) FROM counters") == [(0,)]


@settings(
    max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(commit=commits())
def test_a_plan_commits_and_leaves_what_the_changes_say(
    planned_driver: SessionSource, planned_dsn: str, commit: Commit
):
    # given
    planned = planned_or_none(commit)
    assume(planned is not None)
    assert planned is not None
    store(planned_dsn, SEALED, commit.database)
    # when
    reply = committed(planned_driver, compiled_plan(planned))
    # then
    assert isinstance(reply, Completed), reply
    assert stored(planned_dsn, SEALED) == {**commit.expected, Case: {}, Badge: {}}


@pytest.fixture
def planned_dsn(database_dsn: str) -> str:
    """The database of one generated commit after the other."""
    create_tables(database_dsn, SEALED)
    return database_dsn


@pytest.fixture
def planned_driver(planned_dsn: str, driver: SessionSource) -> SessionSource:
    return driver
