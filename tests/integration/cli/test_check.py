"""``platina check`` on a project, as CI runs it (#26, design 3.7)."""

import pytest

from tests.support.codegen import SHOP, edit, write_shop
from tests.support.database import execute
from tests.support.internal import role
from tests.support.migrations import create_declared, platina, platina_offline


@pytest.fixture
def shop(tmp_path):
    """A project with an entity, a query and the module generated from it."""
    write_shop(tmp_path)
    return tmp_path


@pytest.fixture
def ready(shop, database_dsn):
    """The project, and a database with its tables."""
    create_declared(SHOP, database_dsn)
    platina(shop, database_dsn, "gen", "--existing")
    return shop


def test_a_project_in_order_passes(ready, database_dsn):
    # when
    found = platina(ready, database_dsn, "check")
    # then
    assert (found.returncode, found.stderr) == (0, "")
    assert found.stdout == (
        "shop.app:app: 1 entity, sealed\n"
        "the generated queries are up to date\n"
        "the database is as declared\n"
    )


def test_every_problem_is_reported_at_once(ready, database_dsn):
    # given
    execute(
        database_dsn,
        "ALTER TABLE orders DROP COLUMN n",
        "ALTER TABLE orders ALTER status DROP NOT NULL",
        "CREATE TABLE stray (id int)",
    )
    edit(ready / "shop/queries/orders.sql", "n > :least", "n < :least")
    # when
    found = platina(ready, database_dsn, "check")
    # then
    assert found.returncode == 1
    assert found.stderr == (
        "shop.app:app has 3 problem(s)\n"
        "  Queries: shop/generated/sql.py is out of date\n"
        "  Database: orders.status: declared text NOT NULL, is text\n"
        "  Database: orders.n: the column does not exist\n"
        "  Note: no entity declares the table stray\n"
        "  Fix: run `platina gen` and commit what it writes; `platina migrate up` applies the "
        "migrations, `platina migrate new` writes what is missing in them\n"
    )


def test_a_declaration_that_seal_refuses_is_the_only_thing_said(ready, database_dsn):
    # given
    edit(ready / "shop/models.py", "    n: Col[int]", "    n: Col[list[int]]")
    # when
    found = platina(ready, database_dsn, "check")
    # then
    assert found.returncode == 1
    assert found.stderr.startswith("Order.n")


def test_without_a_database_the_rest_is_checked(shop):
    # when: the generated module does not exist yet
    found = platina_offline(shop, "check", "--offline")
    # then
    assert (found.returncode, "shop/generated/sql.py is out of date" in found.stderr) == (1, True)
    assert "Database" not in found.stderr


def test_code_that_imports_what_is_not_generated_is_found(ready):
    # given
    edit(ready / "shop/orders.py", "import OpenOrdersRow", "import OpenOrdersRow, Missing")
    # when
    found = platina_offline(ready, "check", "--offline")
    # then
    assert found.stderr.startswith(
        "the app uses a query that is not generated: cannot import name 'Missing'"
    )
    assert "run `platina gen`" in found.stderr


def test_an_import_that_fails_for_another_reason_is_what_it_is(ready):
    # given
    edit(ready / "shop/orders.py", "from shop.models import Order", "from shop.models import No")
    # when
    found = platina_offline(ready, "check", "--offline")
    # then
    assert "cannot import name 'No' from 'shop.models'" in found.stderr
    assert "platina gen" not in found.stderr


def test_a_mistake_in_a_query_says_where_it_is(ready):
    # given
    (ready / "shop/queries/zero.sql").write_text("\n-- name: open_orders\nSELECT 1 AS n\n")
    # when
    found = platina_offline(ready, "check", "--offline")
    # then
    assert "  Queries: open_orders" in found.stderr
    assert "zero.sql:2" in found.stderr


def test_a_project_with_migrations_has_exactly_what_it_declares(ready, database_dsn):
    # given
    execute(database_dsn, "ALTER TABLE orders ADD legacy text")
    # when
    found = platina(ready, database_dsn, "check")
    # then
    assert "Database: orders.legacy: the column is not declared" in found.stderr
    assert "`platina migrate new`" in found.stderr


def test_a_project_without_migrations_compares_only_a_database_it_is_given(ready, database_dsn):
    # given: another tool migrates, and has a column of its own
    edit(ready / "pyproject.toml", 'migrations = "migrations"\n', "")
    execute(database_dsn, "ALTER TABLE orders ADD legacy text", "CREATE TABLE stray (id int)")
    # when
    alone = platina_offline(ready, "check")
    compared = platina(ready, database_dsn, "check")
    execute(database_dsn, "ALTER TABLE orders DROP COLUMN n")
    broken = platina(ready, database_dsn, "check")
    # then
    assert (alone.returncode, "database" in alone.stdout) == (0, False)
    assert compared.stdout.endswith(
        "no entity declares the table stray\nthe database is as declared\n"
    )
    assert (broken.returncode, "platina migrate" in broken.stderr) == (1, False)


def test_a_query_twice_is_one_problem(ready):
    # given
    (ready / "shop/queries/zero.sql").write_text("\n-- name: open_orders\nSELECT 1 AS n\n")
    # when
    found = platina_offline(ready, "check", "--offline")
    # then
    assert found.stderr.startswith("shop.app:app has 1 problem(s)\n")


def test_the_place_of_a_mistake_in_a_query_stands_next_to_it(ready, database_dsn):
    # given
    (ready / "shop/queries/zero.sql").write_text("\n-- name: open_orders\nSELECT 1 AS n\n")
    execute(database_dsn, "ALTER TABLE orders DROP COLUMN n")
    # when
    found = platina(ready, database_dsn, "check")
    # then
    assert found.stderr.startswith("shop.app:app has 2 problem(s)\n  Queries: open_orders")
    assert found.stderr.index("zero.sql:2") < found.stderr.index("  Database: orders.n")


def test_what_was_found_is_said_when_the_database_does_not_answer(ready):
    # given
    edit(ready / "shop/queries/orders.sql", "n > :least", "n < :least")
    # when
    found = platina(ready, "host=127.0.0.1 port=1 dbname=x", "check")
    # then
    assert found.returncode == 1
    assert found.stderr.startswith(
        "shop.app:app has 2 problem(s)\n  Queries: shop/generated/sql.py is out of date\n"
        "  Database: connection failed"
    )
    assert "run `platina gen`" in found.stderr
    assert "leave it out with `--offline`" in found.stderr


def test_a_role_without_the_right_learns_which_it_needs(ready, database_dsn):
    # given
    with role(database_dsn) as (_, dsn):
        # when
        found = platina(ready, dsn, "check")
    # then
    assert "GRANT CREATE ON DATABASE" in found.stderr
    assert "--offline" not in found.stderr


def test_a_name_that_another_module_lacks_is_not_put_down_to_a_query(ready):
    # given
    edit(
        ready / "shop/orders.py",
        "from shop.models import Order",
        "import shop.models; shop.models.nope\nfrom shop.models import Order",
    )
    # when
    found = platina_offline(ready, "check", "--offline")
    # then
    assert "has no attribute 'nope'" in found.stderr
    assert "platina gen" not in found.stderr


@pytest.mark.parametrize(
    ("line", "missing"),
    [
        ("from shop.generated import nope", "nope"),
        ("import shop.generated.other", "other"),
        ("from shop.generated import sql; sql.nope", "nope"),
    ],
)
def test_any_use_of_what_is_not_generated_is_found(ready, line, missing):
    # given
    edit(
        ready / "shop/orders.py",
        "from shop.models import Order",
        f"{line}\nfrom shop.models import Order",
    )
    # when
    found = platina_offline(ready, "check", "--offline")
    # then
    assert found.stderr.startswith("the app uses a query that is not generated: ")
    assert missing in found.stderr
