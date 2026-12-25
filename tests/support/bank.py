"""The database of ``tests/bank``, a bank that does what a test says, and what a test does to jobs
(#32, ADR-0021)."""

import threading
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from datetime import timedelta
from functools import partial
from typing import Any, Final, LiteralString, Self, cast

import anyio
import psycopg

from platina import App, Bound, ConsumerReport, JobObserver, JobReport, Pool, RunResult
from platina.core.engine.dialect import CompiledSQL, HandedOut, Job
from platina.core.engine.jobs import Ended, settle
from platina.core.errors import PlatinaError
from platina.drivers.psycopg.sync_ import SyncPsycopgDriver
from platina.migrate import JobCount, apply_internal_schema, count_jobs
from platina.migrate.tables import create_tables
from platina.runners.sync_ import drive_sync
from platina.sql.dialects.postgresql.compiler import PostgresCompiler
from platina.sql.dialects.postgresql.jobs import (
    SKIP_JOB,
    WAKE_NEXT,
    rest_jobs,
    take_jobs,
    taken_job,
)
from tests.bank.handlers import NOTHING_LEFT, Bank, Mailer
from tests.bank.models import Payment, State
from tests.bank.usecases import ask_again, request
from tests.support.real_runs import blocked_backend, until_all_is_visible

APPROVE: Final = "tests.bank.handlers.approve"
TELL: Final = "tests.bank.handlers.tell"
RECEIPT: Final = "tests.bank.usecases.write_receipt"
WITHOUT_HANDLERS: Final = ("tests.bank.models", "tests.bank.usecases")
TOLD: Final = "the worker was told to end"

type Answer = str | Exception | float | None
"""An approval, a refusal, an error, or how long the bank takes before it approves."""


class FakeBank:
    """Answers in turn, and ``otherwise`` when it has no answer left. It keeps the calls."""

    def __init__(self, *answers: Answer) -> None:
        self.answers = list(answers)
        self.otherwise: Answer = "ok"
        self.calls: list[tuple[int, str]] = []
        self.called = threading.Condition()
        self.closed = False

    async def approve(self, payment: object, amount: int, key: str) -> str | None:
        with self.called:
            self.calls.append((amount, key))
            self.called.notify_all()
            answer = self.answers.pop(0) if self.answers else self.otherwise
        if isinstance(answer, Exception):
            raise answer
        if answer is None or isinstance(answer, str):
            return answer
        await anyio.sleep(answer)
        return "late"

    def amounts(self) -> list[int]:
        return [amount for amount, _ in self.calls]

    def keys(self) -> set[str]:
        return {key for _, key in self.calls}

    def until_called(self, times: int) -> None:
        with self.called:
            assert self.called.wait_for(lambda: len(self.calls) >= times, 20), self.calls

    @asynccontextmanager
    async def opened(self) -> AsyncIterator[FakeBank]:
        yield self
        self.closed = True


class JobRecorder:
    """An observer of jobs that keeps the reports."""

    def __init__(self) -> None:
        self.reports: list[JobReport] = []
        self.troubles: list[ConsumerReport] = []
        """The passes and takes with an error."""

    def consumed(self, report: ConsumerReport, /) -> None:
        if report.error is not None:
            self.troubles.append(report)

    def job_ended(self, report: JobReport, /) -> None:
        self.reports.append(report)

    def endings(self, handler: str) -> list[str]:
        return [one.ending for one in self.reports if one.handler == handler]

    def attempts(self) -> list[int]:
        return [one.attempt for one in self.reports]

    def waits(self) -> list[timedelta]:
        return [one.wait for one in self.reports if one.ending == "later"]


def fill_bank(dsn: str) -> None:
    create_tables(dsn, App(dsn=dsn, modules=["tests.bank"]).seal().entities)
    apply_internal_schema(dsn)


class PaidShop:
    """The app on a database that ``fill_bank`` filled. Leaving it closes every app it made, for
    the reason ``Market`` has."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._made: list[App] = []
        self.bank = FakeBank()
        self.mailer = Mailer()
        self.recorder = JobRecorder()
        self.app = self.another_app(self.recorder)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        for app in self._made:
            app.close()

    def another_app(self, *plugins: JobObserver, bank: FakeBank | None = None) -> App:
        app = App(dsn=self.dsn, modules=["tests.bank"], pool=Pool(max_size=20), plugins=plugins)
        self._made.append(app)
        app.seal()
        app.provide(Bank, lambda: bank or self.bank)
        app.provide(Mailer, lambda: self.mailer)
        return app

    def other_apps(self, count: int) -> list[App]:
        return [self.another_app() for _ in range(count)]

    def without_handlers(self, *plugins: JobObserver) -> App:
        app = App(dsn=self.dsn, modules=WITHOUT_HANDLERS, plugins=plugins)
        self._made.append(app)
        app.seal()
        return app

    # ------------------------------------------------------------------- runs

    def run(self, *bounds: Bound) -> list[RunResult]:
        with self.app:
            return [self.app.run_sync(bound) for bound in bounds]

    def request(self, *amounts: int) -> list[Any]:
        """The IDs of new payments."""
        return [one.value for one in self.run(*(request.bind(amount=one) for one in amounts))]

    def catch_up(self, app: App | None = None) -> Exception | None:
        """How ``app.catch_up`` ended."""

        async def main(used: App) -> None:
            async with used:
                await used.catch_up()

        try:
            anyio.run(main, app or self.app)
        except Exception as error:
            return error
        return None

    def catch_up_sync(self) -> Exception | None:
        with self.without_handlers(self.recorder) as app:
            try:
                app.catch_up_sync()
            except Exception as error:
                return error
        return None

    def out_of_time(self, *, threads: bool) -> Exception | None:
        """How catching up with next to no time ends, in an app without handlers."""
        with self.without_handlers() as app:
            try:
                if threads:
                    app.catch_up_sync(timeout="1ms")
                else:
                    anyio.run(partial(app.catch_up, timeout="1ms"))
            except Exception as error:
                return error
        return None

    def work_until_stopped(self) -> PlatinaError:
        """Why the worker of an app without handlers ends by itself."""

        async def main(app: App) -> None:
            with anyio.fail_after(20):
                async with app:
                    await _work(app, 1)

        try:
            anyio.run(main, self.without_handlers(self.recorder))
        except PlatinaError as error:
            return error
        raise AssertionError("it goes on")

    @contextmanager
    def working(self, *apps: App, jobs: int = 10) -> Iterator[None]:
        """A worker for each of ``apps`` in a thread of its own, told to end after the block."""
        end = threading.Event()

        async def main(app: App) -> None:
            async with app, anyio.create_task_group() as group:
                group.start_soon(_work, app, jobs)
                await anyio.to_thread.run_sync(end.wait)
                group.cancel_scope.cancel(TOLD)

        with ThreadPoolExecutor(len(apps)) as threads:
            running = [threads.submit(anyio.run, main, app) for app in apps]
            try:
                yield
            finally:
                end.set()
            for one in running:
                one.result(20)

    # ------------------------------------------------------------------- the database

    def execute(self, statement: LiteralString, *values: object) -> None:
        with psycopg.connect(self.dsn) as conn:
            conn.execute(statement, values)

    def query(self, statement: LiteralString, *values: object) -> list[tuple[Any, ...]]:
        with psycopg.connect(self.dsn) as conn:
            return conn.execute(statement, values).fetchall()

    def states(self) -> dict[int, State]:
        """The state of each payment, by its amount."""
        rows = self.query("SELECT amount, state FROM payments")
        return {amount: State(state) for amount, state in rows}

    def versions(self) -> list[int]:
        return [one for (one,) in self.query("SELECT version FROM payments ORDER BY id")]

    def receipts(self) -> list[str]:
        return [one for (one,) in self.query("SELECT text FROM receipts ORDER BY id")]

    def jobs(self, handler: str) -> list[str]:
        """``done``, ``dead``, ``waiting`` for each job, in their order."""
        rows = self.query(
            "SELECT CASE WHEN done_at IS NOT NULL THEN 'done' WHEN dead_at IS NOT NULL "
            "THEN 'dead' ELSE 'waiting' END FROM platina_internal.job WHERE handler = %s "
            "ORDER BY seq",
            handler,
        )
        return [one for (one,) in rows]

    def counted(self, handler: str) -> JobCount:
        (found,) = [one for one in count_jobs(self.dsn) if one.handler == handler]
        return found

    def attempts(self, handler: str) -> list[int]:
        statement = "SELECT attempts FROM platina_internal.job WHERE handler = %s ORDER BY seq"
        return [one for (one,) in self.query(statement, handler)]

    def waits(self) -> list[float]:
        """Minutes until those that nobody has, nor had, may be taken."""
        rows = self.query(
            "SELECT extract(epoch FROM due_at - now())::float8 / 60 FROM platina_internal.job "
            "WHERE done_at IS NULL AND dead_at IS NULL AND attempts = 0 AND due_at > now()"
        )
        return [one for (one,) in rows]

    def requests_of_one_payment(self, count: int) -> None:
        """An event for the amount 0, and ``count`` more of the same payment. The handler asks for no
        use case, so none of them ends the payment for the next."""
        self.bank.otherwise = NOTHING_LEFT
        (payment,) = self.request(0)
        again = [ask_again.bind(payment=Payment.ref(payment), amount=n + 1) for n in range(count)]
        self.run(*again)

    # ------------------------------------------------------------------- a queue without events

    def jobs_of_one_key(self, count: int, *, dead: bool = False, done: int = 0) -> None:
        """``count`` jobs of ``approve`` after ``done`` others; the first of them is at work, or
        ``dead``."""
        self.execute(
            "INSERT INTO platina_internal.job (handler, type, key, payload, done_at) "
            "SELECT %s, 'x', 'one', '{}', CASE WHEN n <= %s THEN now() END "
            "FROM generate_series(1, %s) AS n ORDER BY n",
            APPROVE,
            done,
            done + count,
        )
        self.execute(
            "UPDATE platina_internal.job SET attempts = 1, due_at = now() + interval '1 minute', "
            "dead_at = CASE WHEN %s THEN now() END WHERE seq = %s",
            dead,
            done + 1,
        )

    @contextmanager
    def while_put_aside(self) -> Iterator[None]:
        """Another worker has put the waiting jobs aside. It commits when a transaction of the block
        waits for it."""
        with psycopg.connect(self.dsn) as conn, psycopg.connect(self.dsn, autocommit=True) as watch:
            assert _aside(conn) > 0
            yield
            until = time.monotonic() + 20
            while watch.execute(WAITING).fetchone() == (0,):
                assert time.monotonic() < until, "nothing waited"
                time.sleep(0.01)

    def hand_out_twice(self) -> tuple[HandedOut, HandedOut]:
        """Two workers read the same events: the second waits for the first, which then commits."""
        sealed = self.app.seal()
        dialect = PostgresCompiler(sealed.entities)
        events = [info.name for info in sealed.entities.events]
        reading = dialect.hand_out(APPROVE, events, 1000)[1]
        until_all_is_visible(self.dsn)

        def hand_out(conn: psycopg.Connection) -> HandedOut:
            row = conn.execute(reading.sql.encode(), reading.params).fetchone()
            assert row is not None
            return dialect.handed_out(row)

        def second() -> HandedOut:
            with psycopg.connect(self.dsn) as conn:
                return hand_out(conn)

        with ThreadPoolExecutor(1) as thread, psycopg.connect(self.dsn) as conn:
            first = hand_out(conn)
            late = thread.submit(second)
            blocked_backend(self.dsn)
            conn.commit()
            return first, late.result(20)

    def end_first(self, ending: str) -> Future[None]:
        """End the first job in a thread of its own."""
        thread = ThreadPoolExecutor(1)
        try:
            return thread.submit(self._end_first, ending)
        finally:
            thread.shutdown(wait=False)

    def _end_first(self, ending: str) -> None:
        with psycopg.connect(self.dsn) as conn:
            _end(conn, ending)

    def put_aside_beside_the_end_of_the_first(self, ending: str) -> int:
        """How many jobs another worker puts aside before the end of the first one commits."""
        with psycopg.connect(self.dsn) as conn, psycopg.connect(self.dsn) as other:
            _end(conn, ending)
            return _aside(other)

    def next_job(self) -> int | None:
        """The one that a worker gets now."""
        with psycopg.connect(self.dsn) as conn:
            taken = take_jobs([APPROVE], 10, timedelta(minutes=1))
            row = conn.execute(taken.sql.encode(), taken.params).fetchone()
        return None if row is None else row[0]

    def analyzed_when_only_done(self, done: int) -> None:
        """``done`` jobs of a day ago, and from now on no newer statistics."""
        self.execute("ALTER TABLE platina_internal.job SET (autovacuum_enabled = false)")
        self.execute(
            "INSERT INTO platina_internal.job (handler, type, key, payload, done_at) "
            "SELECT %s, 'x', 'before', '{}', now() - interval '1 day' FROM generate_series(1, %s)",
            APPROVE,
            done,
        )
        self.execute("ANALYZE platina_internal.job")

    def plans_of_a_take(self, *, analyze: bool = True) -> str:
        """PostgreSQL's plans for the statements of a worker that looks for jobs."""
        taken = take_jobs([APPROVE], 10, timedelta(minutes=1))
        return "\n".join(self.plan_of(one, analyze=analyze) for one in (rest_jobs(APPROVE), taken))

    def fail_until_dead(self, attempts: int) -> None:
        """Do the jobs of the use cases ``attempts`` times, each as soon as it may be."""
        for _ in range(attempts):
            self.due_now()
            self.catch_up_sync()

    def catch_up_when_due(self, times: int) -> None:
        for _ in range(times):
            self.due_now()
            self.catch_up()

    def cut_connection_at(self, table: LiteralString) -> None:
        """A worker runs until the server has ended its connection, which waited for ``table``, and
        it has written that down."""
        with psycopg.connect(self.dsn) as conn:
            conn.execute(f"LOCK TABLE {table}")
            with self.working(self.app):
                self.execute("SELECT pg_terminate_backend(%s)", blocked_backend(self.dsn))
                limit = time.monotonic() + 20
                while not self.query("SELECT 1 FROM platina_internal.job WHERE error IS NOT NULL"):
                    assert time.monotonic() < limit, "nothing was written down"
                    time.sleep(0.01)

    def taken_twice(self) -> tuple[Job, Job]:
        """The one job, as two workers have it: the lease of the first is over."""
        self.hand_out_twice()
        return self._taken(), self._taken()

    def _taken(self) -> Job:
        self.due_now()
        (row,) = self.query_plain(take_jobs([APPROVE], 1, timedelta(minutes=1)))
        return taken_job(row)

    def write_down(self, job: Job, ended: Ended) -> None:
        """What a worker writes at the end."""
        engine = settle(job, ended, PostgresCompiler(self.app.seal().entities))
        with SyncPsycopgDriver(self.dsn) as source:
            drive_sync(engine, source, usecase=job.handler)

    def query_plain(self, statement: CompiledSQL) -> list[tuple[Any, ...]]:
        with psycopg.connect(self.dsn) as conn:
            return conn.execute(cast("LiteralString", statement.sql), statement.params).fetchall()

    def due_now(self) -> None:
        """What waits or is leased may be taken, as if the time had passed."""
        self.execute("UPDATE platina_internal.job SET due_at = now() WHERE done_at IS NULL")

    def until(self, handler: str, expected: Sequence[str]) -> None:
        limit = time.monotonic() + 20
        while (found := self.jobs(handler)) != list(expected):
            assert time.monotonic() < limit, found
            time.sleep(0.01)

    def forgets_the_ends(self) -> None:
        """As if every worker had ended right after the commits."""
        self.execute("UPDATE platina_internal.job SET done_at = NULL, due_at = now()")

    def aged_jobs(self, days: int) -> None:
        self.execute(
            "UPDATE platina_internal.job SET done_at = done_at - make_interval(days => %s)", days
        )

    def claims_of_jobs(self) -> int:
        ((count,),) = self.query(
            "SELECT count(*) FROM platina_internal.run_claim WHERE id LIKE 'job:%%'"
        )
        return int(count)

    def history(self) -> list[list[dict[str, Any]]]:
        return [
            one for (one,) in self.query("SELECT history FROM platina_internal.job ORDER BY seq")
        ]

    def plan_of(self, statement: CompiledSQL, *, analyze: bool = True) -> str:
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            if analyze:
                conn.execute("VACUUM ANALYZE platina_internal.job")
                conn.execute("VACUUM ANALYZE platina_internal.run_claim")
            found = conn.execute(f"EXPLAIN {statement.sql}".encode(), statement.params).fetchall()
        return "\n".join(line for (line,) in found)


WAITING: Final = (
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
)


def _aside(conn: psycopg.Connection) -> int:
    rest = rest_jobs(APPROVE)
    return conn.execute(rest.sql.encode(), rest.params).rowcount


def _end(conn: psycopg.Connection, ending: str) -> None:
    """The statements that a worker, or an operator, ends the job 1 with."""
    if ending == "skipped":
        conn.execute(SKIP_JOB.encode(), ("skipped", "so", 1))
    else:
        conn.execute("UPDATE platina_internal.job SET done_at = now() WHERE seq = 1")
    conn.execute(WAKE_NEXT.encode(), (1,))


async def _work(app: App, jobs: int) -> None:
    await app.work(poll="20ms", jobs=jobs)
