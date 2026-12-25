"""Consumers of the event log: their passes without a database, and what a test does to the log
(#31, ADR-0020)."""

import threading
from collections.abc import Generator, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from typing import Any, Final

import anyio
import psycopg

from platina import App, ConsumerReport, PlatinaError
from platina.core.engine.commands import Command, CommitBatch, Ran, Reply, Result
from platina.core.engine.consume import consume
from platina.core.engine.passes import Pass
from platina.core.planner.payload import payload_of
from platina.core.schema.entities import EntityMap
from platina.drivers.psycopg import SyncPsycopgDriver
from platina.migrate import forget_consumer
from platina.runners import drive_sync
from platina.sql.dialects.postgresql.compiler import PostgresCompiler
from tests.support.commits import key
from tests.support.event_log import MARKET, seen
from tests.support.market import Market
from tests.support.real_runs import until_all_is_visible
from tests.support.replay import statements_of

VIEWS: Final = "tests.market.watching.order_views"
DAILY: Final = "tests.market.watching.daily_payments"

DONE: Final = Result("BEGIN")
ENTITIES: Final[EntityMap] = MARKET.entities
RECORD: Final = next(one for one in MARKET.projections.consumed if one.name == VIEWS)
INFO: Final = ENTITIES.event(RECORD.event)


# --------------------------------------------------------------------------- without a database


def log(
    *payloads: str,
    ahead: str | None = None,
    upto: int | None = None,
    more: float | None = None,
    held: float | None = None,
) -> Ran:
    """The answer to the read of a consumer at ``(100, 1)``: events at 101, 102, ... that are
    9, 8, ... seconds old."""
    last = 100 + len(payloads) if upto is None else upto
    head = ("100", 1, ahead, str(last), 1, more, held)
    rows: list[tuple[object, ...]] = [
        (*head, str(101 + at), 1, payload, 9.0 - at) for at, payload in enumerate(payloads)
    ]
    return Ran((DONE, Result("SELECT", rows or [(*head, None, None, None, None)]), DONE))


def view(order: int = 21) -> str:
    """The payload of an event that somebody saw an order."""
    return payload_of(INFO, seen(order))


def passed(*replies: Reply) -> tuple[list[Command], Pass]:
    """A pass of the consumer of ``order_views`` that is answered with ``replies``, all of them."""
    engine = consume(RECORD, INFO, PostgresCompiler(ENTITIES))
    commands = [next(engine)]
    for reply in replies[:-1]:
        commands.append(engine.send(reply))
    try:
        extra = engine.send(replies[-1])
    except StopIteration as stop:
        return commands, stop.value
    raise AssertionError(f"the pass goes on with {extra}")


def kinds(commands: Sequence[Command]) -> list[type[Command]]:
    return [type(command) for command in commands]


def texts(command: Command) -> list[str]:
    return [one.sql for one in statements_of(command)]


def places(commands: Sequence[Command]) -> list[tuple[str, str]]:
    """From and to which transaction each commit moves the consumer, which has a place."""
    found: list[tuple[str, str]] = []
    for command in commands:
        if isinstance(command, CommitBatch):
            after, _, _, before, _, _ = command.statements[1].params
            found.append((str(before), str(after)))
    return found


# --------------------------------------------------------------------------- on a database


class Watcher:
    """An observer of consumers that keeps the reports."""

    def __init__(self) -> None:
        self.reports: list[ConsumerReport] = []
        self.changed = threading.Condition()

    def consumed(self, report: ConsumerReport, /) -> None:
        with self.changed:
            self.reports.append(report)
            self.changed.notify_all()

    def of(self, projection: str) -> list[ConsumerReport]:
        return [one for one in self.reports if one.projection == projection]

    def events(self, projection: str) -> int:
        return sum(one.events for one in self.of(projection))

    def longest_held(self) -> timedelta:
        return max(one.held or timedelta(0) for one in self.reports)

    def outcomes(self, projection: str) -> set[str]:
        return {one.outcome for one in self.of(projection)}


class BrokenWatcher:
    """An observer of consumers that fails."""

    def consumed(self, report: ConsumerReport, /) -> None:
        raise RuntimeError(f"cannot take {report.projection}")


def caught_up(market: Market, variant: str, **options: str) -> None:
    if variant == "catch_up_sync":
        with market.app:
            market.app.catch_up_sync(**options)
        return
    anyio.run(_catch_up, market.app, options)


async def _catch_up(app: App, options: dict[str, str]) -> None:
    async with app:
        await app.catch_up(**options)


@contextmanager
def worker(app: App, watcher: Watcher, *, poll: str = "20ms") -> Iterator[Worker]:
    """``app.work()`` in a thread, until the block ends."""
    with ThreadPoolExecutor(1) as thread:
        running = Worker(app, watcher, poll)
        done = thread.submit(anyio.run, running.main)
        try:
            yield running
        finally:
            running.ending.set()
            done.result(20)


class Worker:
    def __init__(self, app: App, watcher: Watcher, poll: str) -> None:
        self._app = app
        self._poll = poll
        self._watcher = watcher
        self.ending = threading.Event()
        self.error: PlatinaError | None = None

    async def main(self) -> None:
        async with self._app, anyio.create_task_group() as group:
            group.start_soon(self._work)
            while not self.ending.is_set():  # noqa: ASYNC110 - it is set in another thread
                await anyio.sleep(0.01)
            group.cancel_scope.cancel()

    async def _work(self) -> None:
        try:
            await self._app.work(poll=self._poll)
        except PlatinaError as error:
            self.error = error

    def until_applied(self, projection: str, events: int) -> None:
        self._until(lambda: self._watcher.events(projection) >= events)

    def until_ended(self, projection: str, outcome: str) -> None:
        self._until(lambda: outcome in self._watcher.outcomes(projection))

    def _until(self, condition: Any) -> None:
        with self._watcher.changed:
            met = self._watcher.changed.wait_for(condition, 20)
        assert met, (self.error, self._watcher.reports[-3:])


def place_of(market: Market, projection: str) -> tuple[int, int] | None:
    with psycopg.connect(market.dsn) as conn:
        row = conn.execute(
            "SELECT xid::text::bigint, seq FROM platina_internal.consumer WHERE name = %s",
            (projection,),
        ).fetchone()
    return None if row is None else (row[0], row[1])


def put_at(market: Market, projection: str, place: tuple[int, int] | None) -> None:
    assert place is not None
    with psycopg.connect(market.dsn) as conn:
        conn.execute(
            "UPDATE platina_internal.consumer SET xid = %s::text::xid8, seq = %s WHERE name = %s",
            (str(place[0]), place[1], projection),
        )


def last_event(market: Market) -> tuple[int, int]:
    with psycopg.connect(market.dsn) as conn:
        row = conn.execute(
            "SELECT xid::text::bigint, seq FROM platina_internal.event_log "
            "ORDER BY event_log.xid DESC, seq DESC LIMIT 1"
        ).fetchone()
    assert row is not None
    return row[0], row[1]


@contextmanager
def open_transaction(market: Market) -> Iterator[psycopg.Connection]:
    """A transaction with an ID of its own that stays open for the block, and then commits."""
    with psycopg.connect(market.dsn) as conn:
        conn.execute("SELECT pg_current_xact_id()")
        yield conn


def emit_in(conn: psycopg.Connection, order: int) -> None:
    """An event that somebody saw ``order``, in the transaction of ``conn``."""
    conn.execute(
        "INSERT INTO platina_internal.event_log (type, aggregate, aggregate_id, "
        "aggregate_version, position, payload) VALUES (%s, 'a', %s, 0, 0, %s)",
        (INFO.name, str(key(order)), view(order)),
    )


def forgotten_between(market: Market, projection: str) -> Pass:
    """A pass of the consumer that somebody forgets after it has read the log.

    It reads once, so it waits until no transaction of the server hides the last event."""
    until_all_is_visible(market.dsn)

    def forgetting() -> Generator[Command, Reply, Pass]:
        engine = consume(RECORD, INFO, PostgresCompiler(market.entities))
        reply = yield next(engine)
        forget_consumer(market.dsn, projection)
        while True:
            try:
                command = engine.send(reply)
            except StopIteration as stop:
                return stop.value
            reply = yield command

    with SyncPsycopgDriver(market.dsn) as driver:
        return drive_sync(forgetting(), driver, usecase=projection)


class Script:
    """A consumer whose passes end as given."""

    def __init__(self, *passes: Pass) -> None:
        self._passes = list(passes)

    async def __call__(self) -> Pass:
        return self._passes.pop(0)

    @property
    def left(self) -> int:
        return len(self._passes)
