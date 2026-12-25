"""Migrations from the declarations, on PostgreSQL (#25, spike 0004's four criteria): the first
one creates everything, each change is found and applied, a second look finds nothing, and the
way back restores what was there. ``compare_schema`` judges, through PostgreSQL's own catalog."""

import pytest

from platina import DatabaseError, UsageError
from platina.migrate.autogenerate import autogenerate_options
from tests.support.commits import key
from tests.support.database import execute, fetch_plain
from tests.support.internal import run_script
from tests.support.migrations import (
    SHOP,
    add_line,
    changed,
    declared,
    drift,
    migrate,
    migrations,
    platina,
    round_trip,
    write_project,
)

NO_DIFFERENCE = "Alembic finds no difference: no migration written\n"


def test_the_first_migration_creates_everything_and_a_second_finds_nothing(database_dsn, tmp_path):
    # when
    text = migrate(SHOP, tmp_path, database_dsn)
    again = migrations(SHOP, tmp_path, database_dsn).new("again")
    # then
    assert drift(SHOP, database_dsn).differences == ()
    assert again == NO_DIFFERENCE
    assert "use_alter" not in text
    assert len(list(tmp_path.glob("*.py"))) == 1


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("    city: Col[str]\n", "    city: Col[str]\n    zip: Col[str | None]\n"),
        ("    n: Col[int | None]\n", ""),
        ("    n: Col[int | None]\n", "    n: Col[float | None]\n"),
        ("    n: Col[int | None]\n", "    n: Col[int]\n"),
        ("    n: Col[int | None]\n", "    n: Col[int | None] = column(unique=True)\n"),
        ("currency: Col[str] = column(length=3)", "currency: Col[str] = column(length=4)"),
        ("currency: Col[str] = column(length=3)", "currency: Col[str]"),
        ('email: Col[str] = column(unique=True)', "email: Col[str]"),
        ("Order.ratio <= 1.5", "Order.ratio <= 2.5"),
        ("            Check(lambda: Order.ok == True),\n", ""),
        ("Order.created_at.desc())", "Order.created_at)"),
        ("Order.created_at.desc())", "Order.created_at.desc(), Order.n)"),
        ("version_column(trigger=True)", "version_column()"),
        (" = column(server_default=server_now())", ""),
    ],
)  # fmt: skip
@pytest.mark.parametrize("forward", [True, False])
def test_a_change_is_found_applied_and_taken_back(database_dsn, tmp_path, old, new, forward):
    # given
    other = changed(SHOP, old, new)
    before, after = {True: (SHOP, other), False: (other, SHOP)}[forward]
    # when
    there, again, back = round_trip(before, after, tmp_path, database_dsn)
    # then
    assert there.differences == back.differences == ()
    assert again == NO_DIFFERENCE


KEYED = """
import uuid

from platina import Col, Entity, Id, column, pk


class Doc(Entity, table="docs"):
    id: Col[Id[Doc]] = pk()
    code: Col[uuid.UUID]
    n: Col[int]
"""


@pytest.mark.parametrize(
    "after",
    [
        "    id: Col[uuid.UUID]\n    code: Col[Id[Doc]] = pk()\n",
        "    code: Col[Id[Doc]] = pk()\n",
        "    number: Col[Id[Doc]] = pk()\n    code: Col[uuid.UUID]\n",
    ],
    ids=["moved", "old-one-dropped", "new-one-added"],
)
@pytest.mark.parametrize("forward", [True, False])
def test_a_primary_key_over_another_column_is_found(database_dsn, tmp_path, after, forward):
    # given
    other = changed(KEYED, "    id: Col[Id[Doc]] = pk()\n    code: Col[uuid.UUID]\n", after)
    first, second = {True: (KEYED, other), False: (other, KEYED)}[forward]
    # when
    there, again, back = round_trip(first, second, tmp_path, database_dsn)
    # then
    assert there.differences == back.differences == ()
    assert again == NO_DIFFERENCE


def test_a_foreign_key_added_to_a_table_that_exists_is_one_plain_line(database_dsn, tmp_path):
    # given
    migrate(KEYED, tmp_path, database_dsn)
    pointing = changed(
        changed(KEYED, "column, pk", "column, fk, pk"),
        "    n: Col[int]\n",
        "    n: Col[int]\n    before: Col[Id[Doc] | None] = fk(lambda: Doc)\n",
    )
    # when
    text = migrate(pointing, tmp_path, database_dsn)
    # then
    assert "op.create_foreign_key(" in text
    assert "use_alter" not in text


def test_a_change_of_a_type_is_named_because_it_converts_values(database_dsn, tmp_path):
    # given
    before = changed(KEYED, "    n: Col[int]\n", "    n: Col[float]\n")
    migrate(before, tmp_path, database_dsn)
    # when
    said = migrations(KEYED, tmp_path, database_dsn).new("whole numbers")
    # then
    assert (
        "docs.n changes from double precision to bigint: PostgreSQL may convert the values that are "
        "stored\n"
    ) in said


def test_a_length_or_a_scale_that_somebody_added_is_found(database_dsn, tmp_path):
    # given
    migrate(SHOP, tmp_path, database_dsn)
    execute(database_dsn, 'ALTER TABLE "Orders 1.0" ALTER total_amount TYPE numeric(6,2)')
    # when
    migrate(SHOP, tmp_path, database_dsn)
    # then
    assert drift(SHOP, database_dsn).differences == ()


def test_the_internal_schema_is_no_part_of_a_comparison_of_every_schema():
    # given
    include = autogenerate_options(declared(SHOP))["include_name"]
    # when / then
    assert not include("platina_internal", "schema", {})
    assert include("public", "schema", {})
    assert include("platina_internal", "table", {})


def test_an_entity_that_is_added_later_gets_its_table(database_dsn, tmp_path):
    # given
    without_ticks = SHOP[: SHOP.index("class Tick(")]
    # when
    there, again, back = round_trip(without_ticks, SHOP, tmp_path, database_dsn)
    # then
    assert there.differences == back.differences == back.undeclared == ()
    assert again == NO_DIFFERENCE


def test_a_table_that_nothing_declares_is_named_and_left(database_dsn, tmp_path):
    # given
    execute(database_dsn, "CREATE TABLE legacy (id int)", "INSERT INTO legacy VALUES (1)")
    without_ticks = SHOP[: SHOP.index("class Tick(")]
    migrate(SHOP, tmp_path, database_dsn)
    # when
    said = migrations(without_ticks, tmp_path, database_dsn).new("forgot a module")
    # then
    assert "no entity declares the table legacy: it is left as it is\n" in said
    assert "no entity declares the table ticks: it is left as it is\n" in said
    assert "no migration written" in said
    assert drift(without_ticks, database_dsn).undeclared == ("legacy", "ticks")
    assert drift(without_ticks, database_dsn).differences == ()


def test_the_way_back_keeps_the_ids_of_the_runs(database_dsn, tmp_path):
    # given
    migrate(SHOP, tmp_path, database_dsn)
    execute(database_dsn, "INSERT INTO platina_internal.run_claim VALUES ('run-1')")
    # when
    migrations(SHOP, tmp_path, database_dsn).down("base")
    # then
    assert fetch_plain(database_dsn, "SELECT id FROM platina_internal.run_claim") == [("run-1",)]
    assert "ticks: the table does not exist" in drift(SHOP, database_dsn).differences


def test_the_sql_of_a_migration_can_be_run_by_hand(database_dsn, tmp_path):
    # given
    made = migrations(SHOP, tmp_path, database_dsn)
    made.new("first")
    execute(database_dsn, "DROP TABLE alembic_version")  # as in the database it is for
    # when
    run_script(database_dsn, [made.up(sql=True)])
    # then
    assert drift(SHOP, database_dsn).differences == ()


def test_the_sql_of_a_migration_has_the_names_and_values_as_they_are(database_dsn, tmp_path):
    # given: a table with a percent sign, and a line of the user's with values
    source = changed(KEYED, 'table="docs"', 'table="50%"')
    made = migrations(source, tmp_path, database_dsn)
    made.new("first")
    add_line(
        tmp_path,
        "op.execute(sa.table('50%', sa.column('id', sa.Text()), sa.column('code', sa.Text()), "
        "sa.column('n', sa.BigInteger())).insert().values("
        f"id=sa.cast('{key(1)}', sa.Uuid()), code=sa.cast('{key(2)}', sa.Uuid()), n=3))",
    )
    execute(database_dsn, "DROP TABLE alembic_version")
    # when
    run_script(database_dsn, [made.up(sql=True)])
    # then
    assert drift(source, database_dsn).differences == ()
    assert fetch_plain(database_dsn, 'SELECT id, n FROM "50%"') == [(key(1), 3)]


def test_a_migration_that_fails_changes_nothing(database_dsn, tmp_path):
    # given
    migrate(SHOP, tmp_path, database_dsn)
    execute(database_dsn, "INSERT INTO ticks (n) VALUES (NULL)")
    required = changed(
        SHOP, "    n: Col[int | None]\n", "    n: Col[int]\n    m: Col[int | None]\n"
    )
    made = migrations(required, tmp_path, database_dsn)
    made.new("requires n")
    # when
    with pytest.raises(DatabaseError) as raised:
        made.up()
    # then
    assert raised.value.sqlstate == "23502"
    assert drift(SHOP, database_dsn).differences == ()


def test_the_internal_schema_as_the_default_one_is_refused(database_dsn, tmp_path):
    # given
    migrate(SHOP, tmp_path, database_dsn)
    dsn = f"{database_dsn} options='-c search_path=platina_internal,public'"
    # when / then
    with pytest.raises(UsageError, match="where Platina keeps its own tables"):
        migrations(SHOP, tmp_path, dsn).new("would drop run_claim")
    with pytest.raises(UsageError, match="where Platina keeps its own tables"):
        drift(SHOP, dsn)


def test_the_commands_migrate_a_project(database_dsn, tmp_path):
    # given
    write_project(tmp_path, SHOP)
    # when
    new = platina(tmp_path, database_dsn, "migrate", "new", "first tables")
    up = platina(tmp_path, database_dsn, "migrate", "up")
    status = platina(tmp_path, database_dsn, "migrate", "status")
    write_project(tmp_path, SHOP.replace("    n: Col[int | None]\n", ""))
    second = platina(tmp_path, database_dsn, "migrate", "new", "second")
    up_again = platina(tmp_path, database_dsn, "migrate", "up")
    down = platina(tmp_path, database_dsn, "migrate", "down", "base")
    # then
    (file,) = (tmp_path / "migrations").glob("*_first_tables.py")
    assert new.stdout == f"wrote {file.resolve()}: read it before you apply it\n"
    assert up.stdout == status.stdout == f"the database is at {file.name[:12]} (head)\n"
    assert "_second.py" in second.stdout
    assert file.name[:12] not in up_again.stdout
    assert down.stdout == "the database is at no migration\n"
    assert new.stderr + up.stderr + status.stderr + down.stderr == ""


def test_an_older_database_is_not_compared(database_dsn, tmp_path):
    # given
    made = migrations(SHOP, tmp_path, database_dsn)
    made.new("first")
    # when / then
    with pytest.raises(UsageError, match="Target database is not up to date"):
        made.new("second")
