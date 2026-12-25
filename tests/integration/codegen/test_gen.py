"""``platina gen`` on PostgreSQL (#24, design 4.9, 8.5, ADR-0019)."""

from decimal import Decimal

import pytest

from platina import DatabaseError
from platina.codegen import generate
from tests.market.generated import sql
from tests.support.codegen import (
    SHOP,
    committed_module,
    described_module,
    described_types,
    edit,
    market_entities,
    rows_of_one_query,
    scratch_databases,
    write_project_with,
    write_shop,
)
from tests.support.database import execute
from tests.support.internal import role
from tests.support.market import Market, fill_market
from tests.support.migrations import create_declared, declared, migrations, platina
from tests.support.queries import order, rows


@pytest.fixture
def market(templates):
    with templates.copy(fill_market) as dsn, Market(dsn) as market:
        yield market


def test_the_committed_module_is_what_the_database_describes(market):
    # when / then
    assert described_module(market.dsn) == committed_module()


def test_a_generated_function_runs_like_any_query(market):
    # when
    sales = rows(market, "sync", sql.variant_sales(at_least=1, rows=2))
    lines = rows(market, "sync", sql.order_lines(orders=[order(21)], status=None))
    none = rows(market, "sync", sql.order_lines(orders=[order(21)], status="paid"))
    # then
    assert sales == [
        sql.VariantSalesRow(variant="jam", sold=2, dearest=Decimal(5)),
        sql.VariantSalesRow(variant="rye", sold=1, dearest=Decimal(7)),
    ]
    assert (len(lines), lines[0].variant, none) == (2, "tea", [])


def test_a_project_generates_from_its_migrations(database_dsn, tmp_path):
    # given: the app imports the module that does not exist yet
    target = write_shop(tmp_path)
    platina(tmp_path, database_dsn, "migrate", "new", "first")
    # when
    stale = platina(tmp_path, database_dsn, "gen", "--check")
    made = platina(tmp_path, database_dsn, "gen")
    checked = platina(tmp_path, "host=nowhere.invalid", "gen", "--check")
    # then
    assert (stale.returncode, "shop/generated/sql.py is out of date" in stale.stderr) == (1, True)
    assert (made.stdout, made.stderr) == ("wrote shop/generated/sql.py\n", "")
    assert (checked.returncode, checked.stdout) == (0, "the generated queries are up to date\n")
    assert (
        "    id: _platina.Id[_m1.Order]\n    status: _m1.Status\n    n: int | None\n"
    ) in target.read_text()


@pytest.mark.parametrize("problem", [None, KeyError])
def test_the_database_of_the_migrations_is_gone_after_the_block(database_dsn, tmp_path, problem):
    # given
    migrations(SHOP, tmp_path, database_dsn).new("first")
    # when
    during, after = scratch_databases(database_dsn, declared(SHOP), tmp_path, problem)
    # then
    assert (len(during), after) == (1, [])


@pytest.mark.parametrize(
    ("file", "old", "new", "status"),
    [
        ("shop/queries/orders.sql", "n > :least", "n >= :least", 1),
        ("shop/models.py", "    n: Col[int]", "    n: Col[float]", 1),
        ("shop/models.py", "class Status(", "class State(enum.StrEnum): ...\n\n\nclass Status(", 0),
        ("shop/generated/sql.py", "n: int | None", "n: str | None", 1),
    ],
)
def test_a_change_of_the_sql_or_of_its_tables_is_out_of_date(
    database_dsn, tmp_path, file, old, new, status
):
    # given
    write_shop(tmp_path)
    create_declared(SHOP, database_dsn)
    platina(tmp_path, database_dsn, "gen", "--existing")
    # when
    edit(tmp_path / file, old, new)
    found = platina(tmp_path, database_dsn, "gen", "--check")
    # then
    assert found.returncode == status


def test_a_change_that_no_migration_makes_yet_is_refused(database_dsn, tmp_path):
    # given
    write_shop(tmp_path)
    platina(tmp_path, database_dsn, "migrate", "new", "first")
    edit(tmp_path / "shop/models.py", "    n: Col[int]", "    n: Col[float]")
    # when
    early = platina(tmp_path, database_dsn, "gen")
    platina(tmp_path, database_dsn, "migrate", "up")
    platina(tmp_path, database_dsn, "migrate", "new", "second")
    made = platina(tmp_path, database_dsn, "gen")
    # then
    assert (early.returncode, made.returncode) == (1, 0)
    assert "orders.n: declared double precision NOT NULL, is bigint NOT NULL" in early.stderr
    assert "platina migrate new" in early.stderr


def test_an_app_that_keeps_a_query_as_a_constant_can_generate(database_dsn, tmp_path):
    # given
    write_shop(tmp_path)
    (tmp_path / "shop/reports.py").write_text(
        "from shop.generated import sql\n\nBIG = sql.open_orders(least=100)\n"
    )
    create_declared(SHOP, database_dsn)
    # when
    first = platina(tmp_path, database_dsn, "gen", "--existing")
    again = platina(tmp_path, database_dsn, "gen", "--check")
    # then
    assert (first.returncode, again.returncode, again.stderr) == (0, 0, "")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            "ALTER TABLE orders ALTER n TYPE double precision",
            "orders.n is double precision, and declared as bigint",
        ),
        (
            "ALTER TABLE orders ALTER n TYPE bigint[] USING ARRAY[n]",
            "orders.n is bigint[], and declared as bigint",
        ),
        ("ALTER TABLE orders DROP n, ADD m bigint", "orders has no column n"),
    ],
)
def test_a_database_that_is_not_as_declared_is_refused(database_dsn, tmp_path, change, message):
    # given
    write_shop(tmp_path)
    (tmp_path / "shop/queries/orders.sql").write_text(
        "-- name: open_orders\nSELECT count(*) AS n FROM orders\n"
    )
    create_declared(SHOP, database_dsn)
    execute(database_dsn, change)
    # when
    found = platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert (found.returncode, message in found.stderr) == (1, True), found.stderr


def test_every_query_and_every_text_column_is_compared(database_dsn, tmp_path):
    # given: a second file names the table that differs, and a column has a length
    write_shop(tmp_path)
    longer = SHOP + (
        '\n\nclass Note(Entity, table="notes"):\n    id: Col[Id[Note]] = pk()\n'
        "    text: Col[str] = column(length=10)\n    n: Col[int]\n"
    )
    source = longer.replace("Id, pk", "Id, column, pk")
    (tmp_path / "shop/models.py").write_text(source)
    (tmp_path / "shop/queries/second.sql").write_text("-- name: texts\nSELECT text FROM notes\n")
    create_declared(source, database_dsn)
    # when
    fits = platina(tmp_path, database_dsn, "gen", "--existing")
    execute(database_dsn, "ALTER TABLE notes ALTER n TYPE text")
    differs = platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert (fits.returncode, fits.stderr) == (0, "")
    assert differs.stderr.count(" is text, and declared as ") == 1


def test_a_table_whose_name_is_a_part_of_a_word_is_not_compared(database_dsn, tmp_path):
    # given: the query reads another table
    write_shop(tmp_path)
    (tmp_path / "shop/queries/orders.sql").write_text(
        "-- name: open_orders\nSELECT count(*) AS n FROM old_orders\n"
    )
    create_declared(SHOP, database_dsn)
    execute(database_dsn, "CREATE TABLE old_orders ()", "ALTER TABLE orders DROP n")
    # when
    found = platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert (found.returncode, found.stderr) == (0, "")


def test_platinas_own_tables_may_come_from_outside_the_migrations(database_dsn, tmp_path):
    # given: so that the first migration does not make them
    write_shop(tmp_path)
    platina(tmp_path, database_dsn, "internal-schema", "apply")
    platina(tmp_path, database_dsn, "migrate", "new", "first")
    # when
    found = platina(tmp_path, database_dsn, "gen")
    # then
    assert (found.returncode, found.stderr) == (0, "")


def test_a_role_that_may_not_create_a_database_learns_of_the_other_way(database_dsn, tmp_path):
    # given
    write_shop(tmp_path)
    platina(tmp_path, database_dsn, "migrate", "new", "first")
    # when
    with role(database_dsn) as (_, dsn):
        found = platina(tmp_path, dsn, "gen")
    # then
    assert "permission denied to create database" in found.stderr
    assert "platina gen --existing" in found.stderr


def test_an_app_that_no_longer_fits_its_old_module_can_generate(database_dsn, tmp_path):
    # given: a project without migrations, whose app already uses the new name of a parameter
    write_shop(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[tool.platina]\napp = "shop.app:app"\n')
    create_declared(SHOP, database_dsn)
    platina(tmp_path, database_dsn, "gen")
    edit(tmp_path / "shop/queries/orders.sql", "n > :least", "n > :lowest")
    (tmp_path / "shop/reports.py").write_text(
        "from shop.generated import sql\nfrom shop.generated.sql import OpenOrdersRow\n\n"
        "NAMES = {sql.OpenOrdersRow: 'open'}\nBIG = sql.open_orders(lowest=100)\n"
        "NAME = NAMES[OpenOrdersRow]\n"
    )
    # when
    made = platina(tmp_path, database_dsn, "gen")
    checked = platina(tmp_path, database_dsn, "gen", "--check")
    # then
    assert (made.stdout, made.stderr) == ("wrote shop/generated/sql.py\n", "")
    assert checked.returncode == 0


@pytest.mark.parametrize(
    ("line", "noted"),
    [
        ("NAME = sql.open_orders(least=1).name", True),
        ("raise KeyError", False),
    ],
)
def test_an_import_that_looks_at_a_placeholder_is_told_what_it_is(
    database_dsn, tmp_path, line, noted
):
    # given
    write_shop(tmp_path, repository=False)
    use = "from shop.generated import sql\n\n" * noted
    (tmp_path / "shop/reports.py").write_text(f"{use}{line}\n")
    # when
    found = platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert "the module shop.reports cannot be imported" in found.stderr
    assert ("is a placeholder" in found.stderr) == noted


def test_what_platina_refuses_itself_is_not_put_down_to_a_placeholder(database_dsn, tmp_path):
    # given: a placeholder is in use, and an entity is wrong
    write_shop(tmp_path)
    edit(tmp_path / "shop/models.py", "    n: Col[int]", "    n: Col[list[int]]")
    # when
    found = platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert found.stderr.startswith("Order.n")
    assert "is a placeholder" not in found.stderr


def test_a_module_in_the_place_of_the_package_is_not_shadowed(database_dsn, tmp_path):
    # given
    target = write_shop(tmp_path, repository=False)
    (tmp_path / "shop/generated.py").write_text("LIMIT = 3\n")
    (tmp_path / "shop/limits.py").write_text("from shop.generated import LIMIT\n")
    create_declared(SHOP, database_dsn)
    # when
    found = platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert "shop/generated.py is in the way of the package `generated`" in found.stderr
    assert not target.parent.exists()


KEYS = """
from platina import Col, Entity, Id, fk, pk


class Code(Entity, table="Codes 1.0"):
    id: Col[Id[Code]] = pk()


class Use(Entity, table="uses"):
    id: Col[int] = pk(generated="identity")
    code_id: Col[Id[Code]] = fk(lambda: Code)
    next_id: Col[int | None] = fk(lambda: Use)
"""


def test_a_key_has_the_class_that_its_entity_gives_it(database_dsn, tmp_path):
    # given: a table whose name needs quotes, and a key that is a number
    target = write_project_with(
        tmp_path, KEYS, 'SELECT c.id, u.code_id, u.next_id FROM "Codes 1.0" AS c, uses AS u'
    )
    create_declared(KEYS, database_dsn)
    # when
    platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert (
        "    id: _platina.Id[_m1.Code] | None\n"
        "    code_id: _platina.Id[_m1.Code] | None\n"
        "    next_id: int | None\n"
    ) in target.read_text()


CODES = """
from platina import Col, Entity, pk


class Code(Entity, table="codes"):
    id: Col[int] = pk(generated="identity")
"""


@pytest.mark.parametrize(
    ("condition", "given"),
    [("code = :code", {"code": "abc"}), ("code = ANY(:codes)", {"codes": ["abc"]})],
)
def test_a_padded_text_is_compared_as_a_whole(database_dsn, tmp_path, condition, given):
    # given: a table of another program, and a value that begins like another
    execute(
        database_dsn,
        "CREATE TABLE legacy (n bigint, code char(3))",
        "INSERT INTO legacy VALUES (1, 'abc'), (2, 'a')",
    )
    # when
    found = rows_of_one_query(
        tmp_path, database_dsn, CODES, f"SELECT n FROM legacy WHERE {condition}", given
    )
    # then
    assert found == [(1,)]


def test_a_type_of_the_database_is_known_by_what_it_is_made_of(database_dsn):
    # given
    execute(
        database_dsn,
        "CREATE DOMAIN short AS char(3)",
        "CREATE DOMAIN code AS short",
        "CREATE TYPE mood AS ENUM ('sad')",
        "CREATE TABLE things (code code, codes char(3)[], mood mood, local timestamp)",
    )
    query = (
        "SELECT * FROM things WHERE code = $1::code AND codes = $2 AND mood = ANY($3) AND $4 = mood"
    )
    # when
    parameters, columns = described_types(database_dsn, query)
    # then
    assert parameters == [
        ("bpchar", False, False),
        ("bpchar[]", False, True),
        ("mood[]", True, True),
        ("mood", True, False),
    ]
    assert columns == ["bpchar", "bpchar[]", "mood", "timestamp without time zone"]


def test_two_queries_that_give_one_class_are_refused(database_dsn, tmp_path):
    # given
    write_shop(tmp_path)
    (tmp_path / "shop/queries/more.sql").write_text("-- name: open__orders\nSELECT 1 AS n\n")
    # when
    found = platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert "gives the same class OpenOrdersRow" in found.stderr


def test_the_database_as_it_is_and_a_query_that_is_gone(database_dsn, tmp_path):
    # given
    target = write_shop(tmp_path, repository=False)
    create_declared(SHOP, database_dsn)
    # when
    made = platina(tmp_path, database_dsn, "gen", "--existing")
    again = platina(tmp_path, database_dsn, "gen", "--existing")
    (tmp_path / "shop/queries/orders.sql").unlink()
    left = platina(tmp_path, database_dsn, "gen", "--existing")
    checked = platina(tmp_path, database_dsn, "gen", "--check")
    # then
    assert made.stdout == "wrote shop/generated/sql.py\n"
    assert again.stdout == "shop/generated/sql.py is up to date\n"
    assert left.stdout == "shop has no queries any more: delete shop/generated/sql.py\n"
    assert (checked.returncode, target.exists()) == (1, True)


def test_a_module_of_the_users_is_never_overwritten(database_dsn, tmp_path):
    # given
    target = write_shop(tmp_path, repository=False)
    target.parent.mkdir()
    target.write_text("MINE = 1\n")
    (target.parent / "other.py").write_text("YOURS = 2\n")
    (tmp_path / "shop/limits.py").write_text(
        "from shop.generated.other import YOURS\nfrom shop.generated.sql import MINE\n\n"
        "LIMIT = MINE + YOURS\n"
    )
    create_declared(SHOP, database_dsn)
    # when
    found = platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert "was not written by `platina gen`" in found.stderr
    assert target.read_text() == "MINE = 1\n"


def test_sql_that_postgresql_refuses_names_its_file(database_dsn, tmp_path):
    # given
    write_shop(tmp_path)
    create_declared(SHOP, database_dsn)
    edit(tmp_path / "shop/queries/orders.sql", "SELECT id,", "SELECT missing AS id,")
    # when
    found = platina(tmp_path, database_dsn, "gen", "--existing")
    # then
    assert 'column "missing" does not exist' in found.stderr
    assert "open_orders (" in found.stderr
    assert "orders.sql:2)" in found.stderr


def test_a_database_that_cannot_be_reached_is_a_database_error():
    # when / then
    with pytest.raises(DatabaseError, match="connection"):
        generate(["tests.market"], market_entities(), "host=127.0.0.1 port=1")
