"""Whole runs on real PostgreSQL: the tables a run needs, and the run through a driver (#17)."""

from collections.abc import Generator
from datetime import timedelta

import psycopg

from platina.core.engine.commands import Command, Reply
from platina.core.engine.result import RunResult
from platina.drivers.interface import SessionSource
from platina.runners import drive_sync
from tests.support.database import fetch_plain
from tests.support.replay import Prepared
from tests.support.schema import create_tables, store
from tests.support.shop_rows import shop_rows


def with_tables(dsn: str, given: Prepared) -> Prepared:
    """``given`` with its shop's tables, holding ``shop_rows``, and the table of run IDs. The
    shipped DDL of that one is #63's."""
    create_tables(dsn, given.entities)
    with psycopg.connect(dsn) as conn:
        conn.execute("CREATE SCHEMA platina_internal")
        conn.execute("CREATE TABLE platina_internal.run_claim (id text PRIMARY KEY)")
    store(dsn, given.entities, shop_rows(given.module))
    return given


def run_on(
    source: SessionSource,
    engine: Generator[Command, Reply, RunResult],
    budget: timedelta | None = None,
) -> RunResult:
    return drive_sync(engine, source, usecase="act", budget=budget)


def claims(dsn: str) -> list[object]:
    """The run IDs that committed."""
    return [row[0] for row in fetch_plain(dsn, "SELECT id FROM platina_internal.run_claim")]
