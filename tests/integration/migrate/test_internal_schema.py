"""Platina's own tables, created and upgraded on PostgreSQL (#63, ADR-0009)."""

import os

import pytest

from platina import DatabaseError
from platina.migrate import apply_internal_schema, internal_schema_version
from platina.sql.dialects.postgresql.internal import VERSION, internal_schema
from tests.support.database import execute, fetch_plain
from tests.support.event_log import seeing
from tests.support.internal import (
    COLUMNS,
    apply_at_once,
    command,
    default_isolation,
    environment,
    role,
    run_script,
)
from tests.support.market import Market, fill_market, moving


def test_a_new_database_gets_every_step(database_dsn):
    # when
    applied = apply_internal_schema(database_dsn)
    # then
    assert applied == VERSION
    assert fetch_plain(database_dsn, COLUMNS) == [
        ("consumer", "name", "text", "C"),
        ("consumer", "xid", "xid8", None),
        ("consumer", "seq", "bigint", None),
        ("consumer", "moved_at", "timestamp with time zone", None),
        ("event_log", "xid", "xid8", None),
        ("event_log", "seq", "bigint", None),
        ("event_log", "type", "text", None),
        ("event_log", "aggregate", "text", None),
        ("event_log", "aggregate_id", "text", None),
        ("event_log", "aggregate_version", "bigint", None),
        ("event_log", "position", "integer", None),
        ("event_log", "payload", "jsonb", None),
        ("event_log", "stored_at", "timestamp with time zone", None),
        ("job", "seq", "bigint", None),
        ("job", "id", "uuid", None),
        ("job", "handler", "text", "C"),
        ("job", "type", "text", None),
        ("job", "key", "text", "C"),
        ("job", "payload", "jsonb", None),
        ("job", "stored_at", "timestamp with time zone", None),
        ("job", "due_at", "timestamp with time zone", None),
        ("job", "attempts", "integer", None),
        ("job", "failures", "integer", None),
        ("job", "failed_at", "timestamp with time zone", None),
        ("job", "dead_at", "timestamp with time zone", None),
        ("job", "done_at", "timestamp with time zone", None),
        ("job", "error", "text", None),
        ("job", "history", "jsonb", None),
        ("run_claim", "id", "text", "C"),
        ("run_result", "id", "text", "C"),
        ("run_result", "fingerprint", "bytea", None),
        ("run_result", "result", "jsonb", None),
        ("run_result", "xid", "xid8", None),
        ("run_result", "stored_at", "timestamp with time zone", None),
        ("schema_version", "only_row", "boolean", None),
        ("schema_version", "version", "integer", None),
    ]


def test_an_older_database_keeps_its_rows_and_gets_the_new_step(database_dsn):
    # given
    run_script(database_dsn, internal_schema(1))
    execute(database_dsn, "INSERT INTO platina_internal.run_claim VALUES ('run-1')")
    # when
    applied = apply_internal_schema(database_dsn)
    # then
    assert applied == VERSION
    assert fetch_plain(database_dsn, "SELECT id FROM platina_internal.run_claim") == [("run-1",)]
    assert fetch_plain(database_dsn, "SELECT count(*) FROM platina_internal.event_log") == [(0,)]


def test_a_run_with_an_event_on_an_older_database_names_the_command(database_dsn):
    # given
    fill_market(database_dsn)
    market = Market(database_dsn)
    execute(database_dsn, "DROP TABLE platina_internal.event_log")
    # when / then
    with pytest.raises(DatabaseError, match="or older than this release"):
        market.run("run", seeing(21))


def test_applying_again_keeps_the_rows(database_dsn):
    # given
    apply_internal_schema(database_dsn)
    execute(database_dsn, "INSERT INTO platina_internal.run_claim VALUES ('run-1')")
    # when
    apply_internal_schema(database_dsn)
    # then
    assert fetch_plain(database_dsn, "SELECT id FROM platina_internal.run_claim") == [("run-1",)]


@pytest.mark.parametrize("default", ["read committed", "repeatable read", "serializable"])
def test_deploys_that_apply_at_once_do_not_fail(database_dsn, default):
    # given
    default_isolation(database_dsn, default)
    # when / then
    assert apply_at_once(database_dsn, 6) == [VERSION] * 6


def test_the_statements_run_in_a_migration_of_another_tool(database_dsn):
    # when
    run_script(database_dsn, internal_schema())
    # then
    assert internal_schema_version(database_dsn) == VERSION


def test_a_database_that_a_newer_release_upgraded_is_left_alone(database_dsn):
    # given
    apply_internal_schema(database_dsn)
    execute(database_dsn, "UPDATE platina_internal.schema_version SET version = 99")
    # when / then
    assert apply_internal_schema(database_dsn) == 99


def test_a_database_without_the_tables_has_no_version(database_dsn):
    # when / then
    assert internal_schema_version(database_dsn) is None


def test_a_role_that_may_not_read_the_version_is_not_told_that_there_is_none(database_dsn):
    # given
    apply_internal_schema(database_dsn)
    # when / then
    with (
        role(database_dsn) as (_, dsn),
        pytest.raises(DatabaseError, match="permission denied") as raised,
    ):
        internal_schema_version(dsn)
    assert raised.value.sqlstate == "42501"


@pytest.mark.parametrize("ask", [apply_internal_schema, internal_schema_version])
def test_a_version_table_that_lost_its_row_is_named(database_dsn, ask):
    # given
    apply_internal_schema(database_dsn)
    execute(database_dsn, "DELETE FROM platina_internal.schema_version")
    # when / then
    with pytest.raises(DatabaseError, match="schema_version does not hold the version"):
        ask(database_dsn)


def test_a_missing_table_of_the_app_is_not_taken_for_one_of_platina_s(database_dsn):
    # given
    fill_market(database_dsn)
    market = Market(database_dsn)
    execute(database_dsn, "ALTER TABLE accounts RENAME TO gone")
    # when
    with pytest.raises(DatabaseError, match='relation "accounts" does not exist') as raised:
        market.run("run", moving(1))
    # then
    assert "internal-schema" not in str(raised.value)


def test_a_run_without_the_tables_names_the_command(database_dsn):
    # given
    fill_market(database_dsn)
    market = Market(database_dsn)
    execute(database_dsn, "DROP SCHEMA platina_internal CASCADE")
    # when
    with pytest.raises(DatabaseError) as raised:
        market.run("run", moving(1))
    # then
    assert raised.value.sqlstate == "42P01"
    assert "`platina internal-schema apply` creates and upgrades them" in str(raised.value)


def test_a_role_without_the_grants_is_told_and_with_them_runs(database_dsn):
    # given
    fill_market(database_dsn)
    market = Market(database_dsn)
    # when
    with role(database_dsn, name="platina 5%") as (name, dsn):
        with pytest.raises(DatabaseError, match="--grant-to") as raised:
            market.connected_as(dsn).run("run", moving(1))
        apply_internal_schema(database_dsn, grant_to=name)
        market.connected_as(dsn).run("run", moving(1))
        version = internal_schema_version(dsn)
        market.connected_as(dsn).run("run", seeing(21))
        execute(dsn, "INSERT INTO platina_internal.job (handler, payload) VALUES ('x', '{}')")
        execute(dsn, "UPDATE platina_internal.job SET done_at = now()")
        execute(dsn, "DELETE FROM platina_internal.job")
    # then
    assert version == VERSION
    assert raised.value.sqlstate == "42501"
    assert market.claims() == 2


def test_tables_that_cannot_be_granted_are_not_created(database_dsn):
    # given
    execute(database_dsn, "DROP SCHEMA IF EXISTS platina_internal CASCADE")
    # when
    with pytest.raises(DatabaseError, match="platina_nobody"):
        apply_internal_schema(database_dsn, grant_to="platina_nobody")
    # then
    assert internal_schema_version(database_dsn) is None


def test_the_command_applies_and_shows_the_version(database_dsn):
    # given: no password on the command line
    env = {**os.environ, **environment(database_dsn)}
    # when
    before = command(env, "internal-schema", "version")
    applied = command(env, "internal-schema", "apply")
    after = command(env, "internal-schema", "version")
    # then
    ships = f"this release ships version {VERSION}\n"
    assert before == (0, f"the database has no internal schema; {ships}")
    assert applied == (0, f"the internal schema is at version {VERSION}\n")
    assert after == (0, f"the database has version {VERSION}; {ships}")


def test_the_command_fails_on_a_database_that_is_not_there(database_dsn):
    # when
    status, said = command(
        dict(os.environ), "internal-schema", "apply", "--dsn", f"{database_dsn} dbname=gone"
    )
    # then
    assert status == 1
    assert "cannot connect: " in said
    assert 'database "gone" does not exist' in said
