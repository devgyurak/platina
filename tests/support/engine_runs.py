"""Whole runs on real PostgreSQL: the tables a run needs, and the run through a driver (#17)."""

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from uuid import uuid7

from platina.core.engine.commands import Command, Reply
from platina.core.engine.result import RunResult
from platina.core.engine.run import RunId
from platina.core.plan.options import Retry
from platina.drivers.interface import SessionSource
from platina.drivers.psycopg import SyncPsycopgDriver
from platina.migrate import apply_internal_schema
from platina.migrate.tables import create_tables
from platina.runners import drive_sync
from tests.support.commits import key
from tests.support.database import execute, fetch_plain
from tests.support.replay import SETTINGS, START, Prepared, prepared
from tests.support.schema import store
from tests.support.shop_rows import shop_rows


def with_tables(dsn: str, given: Prepared) -> Prepared:
    """``given`` with its shop's tables, holding ``shop_rows``, and Platina's own tables."""
    create_tables(dsn, given.entities)
    apply_internal_schema(dsn)
    store(dsn, given.entities, shop_rows(given.module))
    return given


def with_orders(dsn: str, parameters: str, rows: int) -> Prepared:
    """A use case that adds one to an order, and ``rows`` orders, numbered from 1. The pages have
    room for another version of each row, and the planner knows how many there are: a write goes
    in no index, and a read takes its row and not the whole table (spike 0003)."""
    given = with_tables(
        dsn,
        prepared(
            f"@usecase\ndef act({parameters}) -> Changes:\n"
            "    return order.set(Order.count.add(1))\n",
            "order=Order.ref(key(1))",
        ),
    )
    order = {"count": 3, "due": START.date(), "paid_at": None, "price_amount": 10}
    many = {key(n): {**order, "id": key(n), "user_id": key(1), "number": n} for n in _upto(rows)}
    user = {key(1): {"id": key(1)}}
    execute(dsn, "ALTER TABLE orders SET (fillfactor = 40)")
    store(dsn, given.entities, {given.module.Order: many, given.module.User: user})
    execute(dsn, "VACUUM (FULL, ANALYZE) orders")
    return given


def side_by_side(dsn: str, given: Prepared, *, runs: int, threads: int) -> list[Exception]:
    """A run for each of the first ``runs`` orders, ``threads`` at a time, each tried once; the
    errors."""
    once = replace(SETTINGS, retry=Retry(max_attempts=1))

    def one(number: int) -> Exception | None:
        order = replace(given, arguments={"order": given.module.Order.ref(key(number))})
        kind = "caller" if number % 2 else "auto"
        try:
            run_on(driver, order.engine(RunId(str(uuid7()), kind), once))
        except Exception as error:
            return error
        return None

    with SyncPsycopgDriver(dsn, max_size=threads) as driver, ThreadPoolExecutor(threads) as pool:
        return [error for error in pool.map(one, _upto(runs)) if error is not None]


def stored_counts(dsn: str) -> list[tuple[object, ...]]:
    """How many orders have which count."""
    return fetch_plain(dsn, "SELECT count, count(*) FROM orders GROUP BY 1 ORDER BY 1")


def _upto(count: int) -> range:
    return range(1, count + 1)


def run_on(
    source: SessionSource,
    engine: Generator[Command, Reply, RunResult],
    budget: timedelta | None = None,
) -> RunResult:
    return drive_sync(engine, source, usecase="act", budget=budget)


def claims(dsn: str) -> list[object]:
    """The run IDs that committed."""
    return [row[0] for row in fetch_plain(dsn, "SELECT id FROM platina_internal.run_claim")]
