"""The pytest plugin in a project of its own (#27)."""

import pytest

from tests.support.codegen import SHOP
from tests.support.migrations import platina, write_project
from tests.support.testkit import CONFTEST, run_pytest, without_migrations

TESTS = """
from platina import Changes, insert, usecase
from platina.testing import TestApp
from shop.models import Order, Status, open_order


def test_the_first(app_with_db: TestApp, pg_database: str) -> None:
    app_with_db.run_sync(open_order.bind(n=1))
    assert app_with_db.query_sync(Order_count()) == [Count(rows=1)]


def test_the_second_has_a_database_of_its_own(app_with_db: TestApp) -> None:
    with app_with_db.expect_roundtrips(max=2):
        app_with_db.run_sync(open_order.bind(n=2))
    assert app_with_db.query_sync(Order_count()) == [Count(rows=1)]
"""
MODELS = (
    SHOP
    + """

from platina import Changes, insert, usecase


@usecase
def open_order(n: int) -> Changes:
    return insert(Order(status=Status.OPEN, n=n))
"""
)
COUNTING = """
from platina import dto, raw


@dto
class Count:
    rows: int


def Order_count():
    return raw(Count, t"SELECT count(*) AS rows FROM orders")

"""


@pytest.fixture
def shop(tmp_path):
    write_project(tmp_path, MODELS)
    return tmp_path


def test_the_databases_have_the_migrations(shop, database_dsn):
    # given
    platina(shop, database_dsn, "migrate", "new", "tables")
    # when
    status, output = run_pytest(shop, COUNTING + TESTS)
    # then
    assert (status, "2 passed" in output) == (0, True), output


def test_a_project_without_migrations_gets_the_declared_tables(shop):
    # given
    without_migrations(shop)
    # when
    status, output = run_pytest(shop, COUNTING + TESTS)
    # then
    assert (status, "2 passed" in output) == (0, True), output


def test_the_schema_can_be_made_by_another_tool(shop):
    # given: a fixture of the project replaces the plugin's
    without_migrations(shop)
    conftest = CONFTEST + (
        "import pytest\n\n@pytest.fixture(scope='session')\n"
        "def platina_schema():\n    return lambda dsn: None\n"
    )
    # when
    status, output = run_pytest(shop, COUNTING + TESTS, conftest)
    # then
    assert status == 1
    assert "platina_internal.run_claim" in output


def test_a_migration_that_is_missing_shows_as_a_missing_table(shop):
    # when: the project has a folder for migrations and none in it
    status, output = run_pytest(shop, COUNTING + TESTS)
    # then
    assert status == 1
    assert 'relation "orders" does not exist' in output
