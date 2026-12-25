"""A project with a ``@process`` handler, for the commands (#32)."""

import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import psycopg

from tests.support.migrations import platina

JOBS_SHOP: Final = """
from platina import (
    Changes, Col, DomainError, Entity, Id, event, insert, pk, process, usecase
)


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()


class Note(Entity, table="notes", aggregate_root=True):
    id: Col[Id[Note]] = pk()
    text: Col[str]


@event(aggregate=lambda: Asked.order_id, ordered=False)
class Asked:
    order_id: Col[Id[Order]]
    text: Col[str]


class Refused(DomainError): ...


@usecase
def note(text: str) -> Changes:
    if text == "bad":
        raise Refused(text)
    return insert(Note(text=text))


@process(on=Asked)
async def approve(event: Asked):
    return note.bind(text=event.text)
"""
APPROVE: Final = "shop.models.approve"


def asked(dsn: str, *texts: str) -> None:
    """Events, as runs store them."""
    with psycopg.connect(dsn) as conn:
        for text in texts:
            payload = {"order_id": "00000000-0000-7000-8000-000000000001", "text": text}
            conn.execute(
                "INSERT INTO platina_internal.event_log "
                "(type, aggregate, aggregate_id, aggregate_version, position, payload) "
                "VALUES ('shop.models.Asked', 'shop.models.Order', '1', 0, 0, %s)",
                (json.dumps(payload),),
            )


def notes(dsn: str) -> list[str]:
    with psycopg.connect(dsn) as conn:
        return [text for (text,) in conn.execute("SELECT text FROM notes").fetchall()]


def until_noted(dsn: str, count: int) -> None:
    """Until ``count`` notes are written and no job is left that could be done."""
    until = time.monotonic() + 20
    while len(notes(dsn)) < count or _waiting(dsn):
        assert time.monotonic() < until, notes(dsn)
        time.sleep(0.02)


def _waiting(dsn: str) -> bool:
    statement = "SELECT FROM platina_internal.job WHERE done_at IS NULL AND dead_at IS NULL"
    with psycopg.connect(dsn) as conn:
        return conn.execute(statement).fetchone() is not None


def jobs_say(folder: Path, dsn: str, *commands: Sequence[str]) -> list[str]:
    """What each command prints."""
    return [platina(folder, dsn, *one).stdout for one in commands]


def numbers(said: str) -> list[str]:
    """The first word of each line."""
    return [line.split()[0] for line in said.splitlines()]
