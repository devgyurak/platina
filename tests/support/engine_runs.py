"""Driving the engine over a real driver (#17). The runners of #19 replace the loop here: it knows
no cancellation and opens no second session."""

import time
from collections.abc import Generator
from datetime import timedelta

import psycopg

from platina.core.engine.commands import (
    Command,
    ConnectionLost,
    DeadlineReached,
    Ran,
    Reply,
    Result,
    Sleep,
    StatementFailed,
    with_budget,
)
from platina.core.engine.result import RunResult
from platina.drivers import interface as driver
from platina.drivers.errors import database_error
from tests.support.database import fetch_plain
from tests.support.replay import Prepared
from tests.support.schema import create_tables, store
from tests.support.shop_rows import shop_rows

NO_BUDGET = timedelta(days=1)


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
    source: driver.SessionSource,
    engine: Generator[Command, Reply, RunResult],
    budget: timedelta = NO_BUDGET,
) -> RunResult:
    deadline = time.monotonic() + budget.total_seconds()
    with source.session() as session:
        command = next(engine)
        while True:
            try:
                command = engine.send(_answer(session, command, deadline))
            except StopIteration as stop:
                result: RunResult = stop.value
                return result


def _answer(session: driver.Session, command: Command, deadline: float) -> Reply:
    remaining = deadline - time.monotonic()
    needed = command.seconds if isinstance(command, Sleep) else 0
    if command.bounded and remaining <= needed:
        return DeadlineReached()
    if isinstance(command, Sleep):
        time.sleep(command.seconds)
        return Ran()
    reply = session.pipeline(with_budget(command.statements, timedelta(seconds=remaining)))
    results = tuple(_result(one) for one in reply.results)
    match reply:
        case driver.Completed():
            return Ran(results)
        case driver.Failed(fault=fault):
            late = time.monotonic() >= deadline
            return StatementFailed(results, database_error(fault, usecase="act"), late)
        case driver.Lost(fault=fault):
            return ConnectionLost(results, database_error(fault, usecase="act"))


def _result(one: driver.StatementResult) -> Result:
    if isinstance(one.rows, driver.UnreadableRows):
        return Result(one.status, database_error(one.rows.fault, usecase="act"))
    return Result(one.status, one.rows)


def claims(dsn: str) -> list[object]:
    """The run IDs that committed."""
    return [row[0] for row in fetch_plain(dsn, "SELECT id FROM platina_internal.run_claim")]
