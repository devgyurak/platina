"""Both runners over the real driver, also in the background (#19)."""

from collections.abc import Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from datetime import timedelta

import anyio
import anyio.from_thread
import psycopg

from platina.core.engine.result import RunResult
from platina.drivers.psycopg import AsyncPsycopgDriver, SyncPsycopgDriver
from platina.runners.async_ import drive_async
from platina.runners.sync_ import drive_sync
from tests.support.runners import Engine, Variant


def run_real(
    variant: Variant, dsn: str, engine: Engine, budget: timedelta | None = None
) -> RunResult:
    if variant == "sync":
        with SyncPsycopgDriver(dsn) as source:
            return drive_sync(engine, source, usecase="act", budget=budget)

    return anyio.run(_run_async, dsn, engine, budget)


async def _run_async(dsn: str, engine: Engine, budget: timedelta | None) -> RunResult:
    async with AsyncPsycopgDriver(dsn) as source:
        return await drive_async(engine, source, usecase="act", budget=budget)


@contextmanager
def running(variant: Variant, dsn: str, engine: Engine) -> Iterator[Future[RunResult]]:
    """The run in the background. ``cancel()`` on the future cancels an async run's scope."""
    with anyio.from_thread.start_blocking_portal() as portal:
        if variant == "sync":
            yield portal.start_task_soon(run_real, "sync", dsn, engine, None)
            return

        yield portal.start_task_soon(_run_async, dsn, engine, None)


def noted(engine: Engine, results: list[RunResult]) -> Engine:
    """``engine``, whose result is also kept for a caller whose run was cancelled."""
    result = yield from engine
    results.append(result)
    return result


def cancel(run: Future[RunResult]) -> bool:
    """Cancel the scope of a run in the background; whether it was still running."""
    return run.cancel()


def blocked_backend(dsn: str) -> int:
    """The backend of this database that waits for a lock, once there is one."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        for _ in range(2_000):
            row = conn.execute(
                "SELECT pid FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ).fetchone()
            if row is not None:
                return int(row[0])
            conn.execute("SELECT pg_sleep(0.005)")
    raise AssertionError("nothing waits for a lock")


def until_all_is_visible(dsn: str) -> None:
    """Wait until every transaction of the server that began before now has ended: a reader of the
    event log stops at the oldest open one, also at one of another database."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        now = conn.execute("SELECT pg_snapshot_xmax(pg_current_snapshot())::text").fetchone()
        for _ in range(4_000):
            passed = conn.execute(
                "SELECT pg_snapshot_xmin(pg_current_snapshot()) >= %s::text::xid8", now
            ).fetchone()
            if passed == (True,):
                return
            conn.execute("SELECT pg_sleep(0.005)")
    raise AssertionError("a transaction of the server stays open")
