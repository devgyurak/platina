"""Runs of a ``TestApp`` side by side, and a project that uses the pytest plugin (#27)."""

import asyncio
import inspect
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any, Final

import anyio
import psycopg

from platina import App, Bound, Id, Observer, RunReport, TxDefaults, dto, select
from platina.testing import TestApp
from tests.support.database import server_dsn
from tests.support.migrations import changed
from tests.venue.models import Seat


def venue_app(*observers: Observer, defaults: TxDefaults | None = None) -> App:
    """The app as a project declares it; its database is never there."""
    return App(
        dsn="host=nowhere",
        modules=["tests.venue"],
        plugins=observers,
        defaults=defaults or TxDefaults(),
    )


class Recorder:
    def __init__(self) -> None:
        self.reports: list[RunReport] = []

    def run_ended(self, report: RunReport, /) -> None:
        self.reports.append(report)


def _ended(error: BaseException | None) -> str:
    return "committed" if error is None else type(error).__name__


def both_async(app: TestApp, *bounds: Bound) -> list[str]:
    """Run them so that all have loaded before one writes; how each ended."""

    async def together() -> list[str]:
        with app.pause_after_load(asyncio.Barrier(len(bounds))):
            found = await asyncio.gather(*map(app.run, bounds), return_exceptions=True)
        return sorted(_ended(one if isinstance(one, BaseException) else None) for one in found)

    return asyncio.run(together())


def both_sync(app: TestApp, *bounds: Bound) -> list[str]:
    """:func:`both_async` with threads: each is in a block of its own."""
    barrier = threading.Barrier(len(bounds))

    def one(bound: Bound) -> str:
        try:
            with app.pause_after_load(barrier):
                app.run_sync(bound)
        except Exception as error:
            return _ended(error)
        return _ended(None)

    with ThreadPoolExecutor(len(bounds)) as pool:
        return sorted(pool.map(one, bounds))


def held_until(
    app: TestApp, meeting: Any, bound: Bound, *, timeout: float = 5, sync: bool | None = None
) -> None:
    """One run that waits at ``meeting``, through the method that fits it or the one ``sync``
    says."""
    blocks = not inspect.iscoroutinefunction(meeting.wait) if sync is None else sync
    with app.pause_after_load(meeting, timeout=timeout):
        if blocks:
            app.run_sync(bound)
        else:
            anyio.run(partial(app.run, bound))


def connections(dsn: str) -> int:
    """How many others are connected to the database."""
    with psycopg.connect(dsn) as conn:
        row = conn.execute(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        ).fetchone()
    assert row is not None
    return int(row[0])


@dto
class SeatId:
    id: Id[Seat]


def seats(app: TestApp) -> list[int]:
    """The numbers of the seats, from a query."""
    found = app.query_sync(select(SeatId, id=Seat.id).order_by(Seat.id))
    return [one.id.int & 0xFFFF for one in found]


def commits(sent: list[tuple[str, ...]]) -> list[int]:
    """How many ``COMMIT``s each round trip had."""
    return [trip.count("COMMIT") for trip in sent]


# --------------------------------------------------------------------------- the plugin

CONFTEST: Final = 'pytest_plugins = ["platina.testing.plugin"]\n'


def run_pytest(folder: Path, tests: str, conftest: str = CONFTEST) -> tuple[int, str]:
    """The exit status and the output of pytest on ``tests`` in the project ``folder``."""
    (folder / "conftest.py").write_text(conftest, encoding="utf-8")
    (folder / "test_shop.py").write_text(tests, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(folder)],
        cwd=folder,
        env={**os.environ, "PLATINA_TEST_DSN": server_dsn()},
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout + done.stderr


def without_migrations(folder: Path) -> None:
    """The project says that another tool migrates its database."""
    file = folder / "pyproject.toml"
    file.write_text(changed(file.read_text(), 'migrations = "migrations"\n', ""))
