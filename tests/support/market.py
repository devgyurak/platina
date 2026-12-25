"""The database of ``tests/market`` and what its tests read back (#21).

Every run here goes through ``App``, as a user's does. :class:`Variant` runs one through ``run`` or
``run_sync``; ``round_trips`` counts what crossed the wire.
"""

import asyncio
import os
import re
import socket
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import copy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from threading import Barrier, Thread, Timer
from time import monotonic, sleep
from typing import Any, Final, Literal, LiteralString, Self, cast

import anyio
import anyio.to_thread
import psycopg
from psycopg.conninfo import make_conninfo

from platina import (
    App,
    Bound,
    ConsumerObserver,
    Id,
    Observer,
    Pool,
    RunReport,
    RunResult,
    TxDefaults,
)
from platina.core.engine.dialect import CompiledSQL
from platina.drivers.psycopg import async_, sync_
from platina.migrate import apply_internal_schema
from platina.migrate.tables import create_tables
from platina.sql.dialects.postgresql.compiler import PostgresCompiler
from platina.sql.dialects.postgresql.internal import grants
from tests.market.models import Account, Address, Item, Money, Order, User
from tests.market.usecases import AddressInput, transfer
from tests.support.commits import key
from tests.support.drivers import collecting_nothing
from tests.support.real_runs import blocked_backend
from tests.support.schema import store, stored

type Variant = Literal["run", "run_sync"]
type Leaving = Literal["with", "close"]

ITEM: Final = {"price_currency": "KRW"}
ORDER: Final = {
    "status": "pending",
    "total_amount": Decimal(0),
    "total_currency": "KRW",
    "user_id": None,
    "version": 1,
}
ADDRESS: Final = {"user_id": key(1), "city": "Seoul"}
NAME: Final = {"first_name": "Ada", "last_name": "L"}


def fill_market(dsn: str) -> None:
    """The market's tables with a user (1) who has the addresses 11 and 12 and lives at 11, the
    order 21 with items 31 (tea, 1) and 32 (jam, 2), the order 22 with items 33 (tea, 3) and
    34 (rye, 1), and the accounts 41 (100), 42 (0) and 43 (0, may overdraw)."""
    with Market(dsn) as market:
        entities = market.entities
    create_tables(dsn, entities)
    apply_internal_schema(dsn)
    store(
        dsn,
        entities,
        {
            User: _rows({"id": key(1), **NAME, "default_address_id": key(11), "version": 1}),
            Address: _rows(
                {"id": key(11), **ADDRESS, "line1": "1 Main"},
                {"id": key(12), **ADDRESS, "line1": "2 Side"},
            ),
            Order: _rows({"id": key(21), **ORDER}, {"id": key(22), **ORDER}),
            Item: _rows(
                _item(31, 21, "tea", 1, 10, 0),
                _item(32, 21, "jam", 2, 5, 1),
                _item(33, 22, "tea", 3, 12, 0),
                _item(34, 22, "rye", 1, 7, 1),
            ),
            Account: _rows(_account(41, 100), _account(42, 0), _account(43, 0, overdraft=True)),
        },
    )


class Market:
    """The app on a database that ``fill_market`` filled.

    Leaving it closes every app it made: a pool that is only collected ends its threads whenever
    that happens, and so in another test."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._made: list[App] = []
        self.app = self.another_app()
        self.entities = self.app.seal().entities

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        for app in self._made:
            app.close()

    def made(self, app: App) -> App:
        """``app``, closed with the market."""
        self._made.append(app)
        return app

    def another_app(self, *plugins: Observer | ConsumerObserver) -> App:
        pool = Pool(max_size=20)
        return self.made(App(dsn=self.dsn, modules=["tests.market"], pool=pool, plugins=plugins))

    def watched_by(self, *observers: Observer | ConsumerObserver) -> Market:
        """The same database through an app with ``observers``."""
        other = copy(self)
        other.app = self.another_app(*observers)
        other.app.seal()
        return other

    @contextmanager
    def while_written(self, statement: LiteralString) -> Iterator[None]:
        """Another transaction runs ``statement`` first, and commits once a transaction of the
        block waits for it."""
        waiting = (
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock'"
        )
        with psycopg.connect(self.dsn) as conn, ThreadPoolExecutor(1) as thread:
            conn.execute(statement)

            def commit_when_waited_for() -> None:
                with psycopg.connect(self.dsn, autocommit=True) as watch:
                    until = time.monotonic() + 20
                    while watch.execute(waiting).fetchone() == (0,):
                        assert time.monotonic() < until, "nothing waited for the row"
                        time.sleep(0.01)
                conn.commit()

            done = thread.submit(commit_when_waited_for)
            yield
            done.result()

    @contextmanager
    def open_writer(self) -> Iterator[None]:
        """A SERIALIZABLE transaction that has written stays open during the block, but at most
        10 s: the server ends it then, so that whoever waits for it without a limit goes on."""
        limit = "-c idle_in_transaction_session_timeout=10s"
        conn = psycopg.connect(self.dsn, options=limit)
        try:
            conn.isolation_level = psycopg.IsolationLevel.SERIALIZABLE
            conn.execute("UPDATE users SET first_name = first_name")
            yield
        finally:
            conn.close()

    def wait_for_a_running_query(self) -> None:
        """Until another connection to this database waits in ``pg_sleep``."""
        statement = (
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event = 'PgSleep'"
        )
        end = monotonic() + 10
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            while conn.execute(statement).fetchone() != (1,):
                assert monotonic() < end, "no query sleeps"
                sleep(0.01)

    def app_with_defaults(self, defaults: TxDefaults) -> App:
        app = self.made(App(dsn=self.dsn, modules=["tests.market"], defaults=defaults))
        app.seal()
        return app

    def app_with(self, *, pool: Pool | None = None, **parameters: str | int) -> App:
        """The same app, sealed, with other connection parameters."""
        app = self.made(
            App(
                dsn=make_conninfo(self.dsn, **parameters),
                modules=["tests.market"],
                pool=pool or Pool(),
            )
        )
        app.seal()
        return app

    def unreachable_app(self) -> App:
        """The same app, sealed, on a port nothing listens on."""
        return self.app_with(port=1)

    def connections(self) -> int:
        """How many connections to this database the server holds, apart from the asking one."""
        with psycopg.connect(self.dsn) as conn:
            row = conn.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND backend_type = 'client backend' AND pid <> pg_backend_pid()"
            ).fetchone()
        assert row is not None
        return int(row[0])

    def connections_left(self, expected: int = 0) -> int:
        """The same once the server has seen every closed one end. No connection is waited for that
        only a garbage collection would close."""
        with collecting_nothing():
            end = monotonic() + 5
            while (found := self.connections()) != expected and monotonic() < end:
                sleep(0.02)
        return found

    def connected_as(self, dsn: str) -> Market:
        """The same database through another conninfo."""
        other = copy(self)
        other.app = self.made(App(dsn=dsn, modules=["tests.market"]))
        other.app.seal()
        return other

    def execute(self, statement: LiteralString) -> None:
        with psycopg.connect(self.dsn) as conn:
            conn.execute(statement)

    def rows(self, cls: type[object]) -> dict[Any, dict[str, Any]]:
        """The committed rows of ``cls``, by key."""
        return stored(self.dsn, self.entities)[cls]

    def columns(self, cls: type[object], *names: str) -> list[tuple[Any, ...]]:
        """Some columns of the committed rows, sorted."""
        return sorted(tuple(row[name] for name in names) for row in self.rows(cls).values())

    def balances(self) -> list[Decimal]:
        rows = self.rows(Account)
        return [rows[key(number)]["balance_amount"] for number in (41, 42, 43)]

    def claims(self) -> int:
        with psycopg.connect(self.dsn) as conn:
            row = conn.execute("SELECT count(*) FROM platina_internal.run_claim").fetchone()
        assert row is not None
        return int(row[0])

    def results(self) -> list[str]:
        """The IDs that have a stored result."""
        with psycopg.connect(self.dsn) as conn:
            return [one for (one,) in conn.execute("SELECT id FROM platina_internal.run_result")]

    def aged_runs(self, *, automatic: int, keys: int, jobs: int) -> None:
        """Runs of 40 days ago, as the engine stores them."""
        made = datetime.now(UTC) - timedelta(days=40)
        old = [f"{_uuid7_at(made)}-7000-8000-{number:012x}" for number in range(automatic + jobs)]
        callers = [(f"key:old-{number}",) for number in range(keys)]
        with psycopg.connect(self.dsn) as conn, conn.cursor() as cursor:
            insert = "INSERT INTO platina_internal.run_claim (id) VALUES (%s)"
            cursor.executemany(insert, [(one,) for one in old[:automatic]])
            cursor.executemany(insert, [(f"job:{one}",) for one in old[automatic:]])
            cursor.executemany(insert, callers)
            cursor.executemany(
                "INSERT INTO platina_internal.run_result (id, fingerprint, result, stored_at) "
                "VALUES (%s, '', '{}', %s)",
                [(one, made) for (one,) in callers],
            )

    def tables_read_whole(self, statement: CompiledSQL) -> list[str]:
        """The tables for which PostgreSQL's plan for ``statement`` is to read every row."""
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute("VACUUM ANALYZE")
            plan = conn.execute(f"EXPLAIN {statement.sql}".encode(), statement.params).fetchall()
        return re.findall(r"Seq Scan on (\w+)", "\n".join(line for (line,) in plan))

    def cut_connections(self) -> None:
        """End every other connection to the database, as a restart of the server does."""
        self.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        )

    def grant(self, name: str) -> None:
        """What an application's role needs."""
        with psycopg.connect(self.dsn) as conn:
            for statement in grants(name):
                conn.execute(statement.encode())

    def reading(self, consumer: str) -> CompiledSQL:
        """What the consumer of a projection reads the log with."""
        record = next(one for one in self.app.seal().projections.consumed if one.name == consumer)
        info = self.entities.event(record.event)
        return PostgresCompiler(self.entities).read_log(record.name, info.name, 1000)[1]

    @staticmethod
    def done_before(results: Sequence[RunResult]) -> list[bool]:
        return [result.already_done for result in results]

    def run(self, variant: Variant, bound: Bound, **options: str) -> RunResult:
        if variant == "run_sync":
            with self.app:
                return self.app.run_sync(bound, **options)
        return anyio.run(self._run, bound, options)

    async def _run(self, bound: Bound, options: dict[str, str]) -> RunResult:
        async with self.app:
            return await self.app.run(bound, **options)

    def one_after_another(self, bounds: Sequence[Bound]) -> None:
        for bound in bounds:
            self.run("run_sync", bound)

    def together(self, bounds: Sequence[Bound]) -> list[RunResult | Exception]:
        """Every run at the same time, and how each ended."""
        return anyio.run(self._together, bounds)

    async def _together(self, bounds: Sequence[Bound]) -> list[RunResult | Exception]:
        ended: list[RunResult | Exception] = []

        async def one(bound: Bound) -> None:
            try:
                ended.append(await self.app.run(bound))
            except Exception as error:
                ended.append(error)

        async with self.app, anyio.create_task_group() as group:
            for bound in bounds:
                group.start_soon(one, bound)
        return ended

    def in_threads(
        self, bounds: Sequence[Bound], app: App | None = None, **options: str
    ) -> list[RunResult]:
        """``run_sync`` from a thread for each, all sharing ``app``, which stays open; without one,
        the market's, which is closed."""
        if app is not None:
            with ThreadPoolExecutor(len(bounds)) as threads:
                return list(threads.map(app.run_sync, bounds))
        barrier = Barrier(len(bounds))

        def one(bound: Bound) -> RunResult:
            barrier.wait()
            return self.app.run_sync(bound, **options)

        with self.app, ThreadPoolExecutor(len(bounds)) as threads:
            return list(threads.map(one, bounds))

    def in_loops(self, bounds: Sequence[Bound]) -> list[object]:
        """``run`` in an event loop and a thread for each, all sharing the app, and how each ended."""
        barrier = Barrier(len(bounds))

        def one(bound: Bound) -> object:
            barrier.wait()
            return ended_within(20, partial(run_in_a_loop, self.app, bound))

        with ThreadPoolExecutor(len(bounds)) as threads:
            return list(threads.map(one, bounds))


@contextmanager
def held_rows(dsn: str) -> Iterator[None]:
    """Every account is locked in the block, so that a transfer waits."""
    with psycopg.connect(dsn) as conn:
        conn.execute("LOCK TABLE accounts")
        yield


def most_connections(
    market: Market, app: App, variant: Variant, bound: Bound, *, runs: int, expected: int
) -> int:
    """The connections while ``runs`` runs of ``app`` want one each and none can end: once there
    are ``expected`` ones, and a moment later."""

    found: list[int] = []

    async def go() -> None:
        async with app, anyio.create_task_group() as group:
            with held_rows(market.dsn):
                for _ in range(runs):
                    if variant == "run":
                        group.start_soon(partial(app.run, bound))
                    else:
                        group.start_soon(anyio.to_thread.run_sync, app.run_sync, bound)
                own = 1
                await anyio.to_thread.run_sync(market.connections_left, expected + own)
                await anyio.sleep(0.3)
                found.append(await anyio.to_thread.run_sync(market.connections) - own)

    anyio.run(go)
    return found[0]


def run_in_a_loop_closed_early(app: App, bound: Bound) -> None:
    """A run in a loop that is closed without cancelling its tasks, as ``asyncio.run`` would."""
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(app.run(bound))
    finally:
        loop.close()


def connections_around_a_fork(
    market: Market, variant: Variant, bound: Bound, *, closing: bool = False
) -> tuple[int, int]:
    """Runs of the app before a fork, in the child and again in the parent, whose pool stays open:
    how many connections the server has before the fork and after the child's work, while both
    processes are there. ``closing``: the child closes the app and runs nothing."""
    app, counts = market.app_with(pool=Pool(max_size=1)), list[int]()

    async def child_runs() -> int:
        await app.run(bound, timeout="30s")
        return market.connections()

    def child() -> int:
        if closing:
            anyio.run(app.aclose)
        elif variant == "run":
            return anyio.run(child_runs)
        else:
            app.run_sync(bound, timeout="30s")
        return market.connections()

    def parent() -> None:
        counts.extend([market.connections_left(1), _in_a_fork(child)])

    async def go() -> None:
        async with app:
            await app.run(bound)
            parent()
            await app.run(bound)

    if variant == "run":
        anyio.run(go)
    else:
        with app:
            app.run_sync(bound)
            parent()
            app.run_sync(bound)
    before, after = counts
    return before, after


def _in_a_fork(work: Callable[[], int]) -> int:
    """What ``work`` returned in a child process, which ends without cleaning up."""
    child = os.fork()
    if child == 0:
        code = 255
        try:
            code = work()
        finally:
            os._exit(code)
    _, status = os.waitpid(child, 0)
    return os.waitstatus_to_exitcode(status)


def connections_after_a_refused_close(market: Market, bound: Bound) -> tuple[object, int]:
    """Both pools are open, and another event loop closes the app."""

    async def go() -> tuple[object, int]:
        async with market.app_with(pool=Pool(max_size=1)) as app:
            await app.run(bound)
            await anyio.to_thread.run_sync(app.run_sync, bound)
            elsewhere = partial(ended_within, 20, partial(anyio.run, app.aclose))
            return await anyio.to_thread.run_sync(elsewhere), market.connections()

    return anyio.run(go)


def cancel_while_it_loads(market: Market, bound: Bound) -> None:
    """Cancel a run that waits for the table of the orders."""

    async def go() -> None:
        async with anyio.create_task_group() as group:
            group.start_soon(market.app.run, bound)
            await anyio.to_thread.run_sync(blocked_backend, market.dsn)
            group.cancel_scope.cancel()

    with psycopg.connect(market.dsn) as other:
        other.execute("LOCK TABLE orders IN ACCESS EXCLUSIVE MODE")
        anyio.run(go)
        other.rollback()


def connections_after_a_cancelled_block(
    market: Market, bound: Bound, ends: Literal["scope", "task"]
) -> int:
    """Both pools are open in an ``async with app:`` that a cancellation ends."""

    async def block() -> None:
        async with market.app as app:
            await app.run(bound)
            await anyio.to_thread.run_sync(app.run_sync, bound)
            opened.set()
            await anyio.sleep(60)

    async def go() -> int:
        async with anyio.create_task_group() as group:
            if ends == "scope":
                group.start_soon(block)
                await opened.wait()
                group.cancel_scope.cancel()
            else:
                task = asyncio.ensure_future(block())
                await opened.wait()
                task.cancel()
                await asyncio.wait([task])
        return market.connections_left()

    opened = anyio.Event()
    return anyio.run(go)


async def aclose_beside_a_ticking_loop(app: App) -> float:
    """The longest time that ``aclose()`` kept the event loop from doing anything else."""
    longest = 0.0

    async def tick() -> None:
        nonlocal longest
        while True:
            at = monotonic()
            await anyio.sleep(0.01)
            longest = max(longest, monotonic() - at)

    async with anyio.create_task_group() as group:
        group.start_soon(tick)
        await anyio.sleep(0.02)
        await app.aclose()
        await anyio.sleep(0.02)
        group.cancel_scope.cancel()
    return longest


def run_once(app: App, variant: Variant, bound: Bound, **options: str) -> RunResult:
    """A run of any app through ``run`` or ``run_sync``."""
    if variant == "run_sync":
        return app.run_sync(bound, **options)
    return run_in_a_loop(app, bound, **options)


def leave(app: App, how: Leaving, variant: Variant, bound: Bound) -> None:
    """A run of ``app``, and its end by ``how``."""

    async def go() -> None:
        if how == "with":
            async with app:
                await app.run(bound)
        else:
            await app.run(bound)
            await app.aclose()

    if variant == "run":
        anyio.run(go)
    elif how == "with":
        with app:
            app.run_sync(bound)
    else:
        app.run_sync(bound)
        app.close()


def ended_within(seconds: float, work: Callable[[], object]) -> object:
    """What ``work`` returned or raised. It has a thread that a failing test can leave behind."""
    ended: list[object] = []

    def run() -> None:
        try:
            ended.append(work())
        except Exception as error:
            ended.append(error)

    thread = Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    assert ended, f"not ended after {seconds} s"
    return ended[0]


def both_ended(*works: Callable[[], object]) -> list[object]:
    """What each returned or raised, one thread for each."""
    with ThreadPoolExecutor(len(works)) as threads:
        return list(threads.map(partial(ended_within, 20), works))


@contextmanager
def silent_app(gone_after: float | None = None) -> Iterator[App]:
    """The market on a server that accepts connections and never answers, and that is gone after some
    seconds: then what waits for it ends."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        host, port = server.getsockname()
        if gone_after is not None:
            Timer(gone_after, server.close).start()
        app = App(dsn=make_conninfo(host=host, port=port, user="u"), modules=["tests.market"])
        app.seal()
        yield app


class Recorder:
    """An observer that keeps the reports."""

    def __init__(self) -> None:
        self.reports: list[RunReport] = []

    def run_ended(self, report: RunReport, /) -> None:
        self.reports.append(report)

    @property
    def last(self) -> RunReport:
        return self.reports[-1]

    def outcomes(self) -> list[str]:
        """How the last attempt of each run ended."""
        return [report.attempts[-1].outcome for report in self.reports]


class Waiting:
    """What an observer may not be: nobody would await it."""

    async def run_ended(self, report: RunReport, /) -> None:
        raise AssertionError(report)


def waiting_later() -> object:
    """An observer whose method is an object that nobody would await."""

    class Later:
        async def __call__(self, report: RunReport, /) -> None:
            raise AssertionError(report)

    found = Broken()
    vars(found)["run_ended"] = Later()
    return found


class Broken:
    """An observer that fails."""

    def run_ended(self, report: RunReport, /) -> None:
        raise RuntimeError(f"cannot take {report.usecase}")


def errors(ended: Sequence[RunResult | Exception]) -> list[type[Exception]]:
    return [type(one) for one in ended if isinstance(one, Exception)]


def messages_of(ended: Sequence[object], cls: type[Exception]) -> list[str]:
    """The message of every ``cls`` among how runs ended."""
    return [str(one.args[0]) for one in ended if isinstance(one, cls)]


def run_ids(results: Sequence[RunResult]) -> list[str]:
    return [result.run_id for result in results]


@contextmanager
def round_trips() -> Iterator[list[list[str]]]:
    """The statements of every pipeline both drivers send in the block, a list for each."""
    sent: list[list[str]] = []
    sync_session: Any = sync_._SyncPsycopgSession  # pyright: ignore[reportPrivateUsage]
    async_session: Any = async_._AsyncPsycopgSession  # pyright: ignore[reportPrivateUsage]
    kept = sync_session.pipeline, async_session.pipeline

    def counted(send: Callable[..., Any], session: Any, statements: Any, /) -> Any:
        sent.append([str(statement.sql) for statement in statements])
        return send(session, statements)

    sync_session.pipeline = lambda session, given: counted(kept[0], session, given)
    async_session.pipeline = lambda session, given: counted(kept[1], session, given)
    try:
        yield sent
    finally:
        sync_session.pipeline, async_session.pipeline = kept


def run_in_a_loop(app: App, bound: Bound, **options: str) -> RunResult:
    """A run in an event loop that ends without closing the app."""
    return anyio.run(partial(app.run, bound, **options))


def run_in_two_loops(app: App, bound: Bound) -> None:
    """A run in one event loop, and one in another without closing the app in between."""
    run_in_a_loop(app, bound)
    run_in_a_loop(app, bound)


def moving(amount: int, src: int = 41, dst: int = 42) -> Bound:
    """A transfer between two accounts."""
    return transfer.bind(
        src=Account.ref(key(src)), dst=Account.ref(key(dst)), amount=Money(amount=Decimal(amount))
    )


def stored_address(number: int, line1: str, city: str) -> AddressInput:
    """A line of the edit screen that shows an address of the user."""
    return AddressInput(id=cast("Id[Address]", key(number)), line1=line1, city=city)


def _uuid7_at(moment: datetime) -> str:
    """The first two groups of a uuid7 made at ``moment``."""
    ms = f"{int(moment.timestamp() * 1000):012x}"
    return f"{ms[:8]}-{ms[8:]}"


def _rows(*rows: dict[str, Any]) -> dict[Any, dict[str, Any]]:
    return {row["id"]: row for row in rows}


def _item(
    number: int, order: int, variant: str, quantity: int, price: int, position: int
) -> dict[str, Any]:
    return {
        "id": key(number),
        "order_id": key(order),
        "variant": variant,
        "quantity": quantity,
        "price_amount": Decimal(price),
        "position": position,
        **ITEM,
    }


def _account(number: int, balance: int, *, overdraft: bool = False) -> dict[str, Any]:
    return {
        "id": key(number),
        "balance_amount": Decimal(balance),
        "balance_currency": "KRW",
        "allow_overdraft": overdraft,
    }
