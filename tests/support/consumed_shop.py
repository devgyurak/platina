"""A project with an async projection, for the commands (#31)."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import psycopg

from tests.support.internal import environment
from tests.support.migrations import platina

SHOP: Final = """
from platina import Col, Entity, Id, Ops, event, pk, projection


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()


@event(aggregate=lambda: Seen.order_id, ordered=False)
class Seen:
    order_id: Col[Id[Order]]


class Views(Entity, table="views"):
    order_id: Col[Id[Order]] = pk(generated="projection")
    views: Col[int]


@projection(on=Seen, into=Views, key=Seen.order_id, mode="async")
def views(event: Seen) -> Ops[Views]:
    return (Views.views.add(1),)
"""
VIEWS: Final = "shop.models.views"


def saw(dsn: str, payload: str = '{"order_id": "00000000-0000-7000-8000-000000000001"}') -> None:
    """An event, as a run stores it."""
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO platina_internal.event_log "
            "(type, aggregate, aggregate_id, aggregate_version, position, payload) "
            "VALUES ('shop.models.Seen', 'shop.models.Order', '1', 0, 0, %s)",
            (payload,),
        )


def views(dsn: str) -> list[int]:
    with psycopg.connect(dsn) as conn:
        return [count for (count,) in conn.execute("SELECT views FROM views").fetchall()]


def consumers_say(folder: Path, dsn: str, *commands: str) -> list[str]:
    """What ``platina consumers`` prints for each command."""
    return [platina(folder, dsn, "consumers", *one.split()).stdout for one in commands]


@contextmanager
def working(folder: Path, dsn: str) -> Iterator[subprocess.Popen[str]]:
    """``platina work`` in a process, killed at the end if it still runs."""
    command = [str(Path(sys.executable).with_name("platina")), "work", "--poll", "20ms"]
    with subprocess.Popen(
        command,
        cwd=folder,
        env={**os.environ, **environment(dsn)},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            yield process
        finally:
            process.kill()


def told_to_end(process: subprocess.Popen[str]) -> tuple[int, str]:
    """The status and the output. On the other stream psycopg may say that it closed a connection
    in the middle of a query."""
    process.send_signal(signal.SIGTERM)
    out, _ = process.communicate(timeout=20)
    return process.returncode, out


def failed(process: subprocess.Popen[str]) -> tuple[int, str]:
    """The status and the errors of a worker that ends by itself."""
    _, err = process.communicate(timeout=20)
    return process.returncode, err


def until_views(dsn: str, count: int) -> None:
    until = time.monotonic() + 20
    while views(dsn) != [count]:
        assert time.monotonic() < until, views(dsn)
        time.sleep(0.02)
