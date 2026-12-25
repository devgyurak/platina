"""The events of ``tests/market`` and the rows they leave in the log (#23)."""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from functools import reduce
from typing import Any, Final, cast
from uuid import UUID

import psycopg
from hypothesis import strategies as st

from platina import Bound, Changes, Id
from platina.app.registry import seal_modules
from platina.core.changes.changes import record_of
from platina.core.planner.events import AppendEvents, plan_events
from platina.core.planner.payload import event_of, payload_of
from platina.core.schema.entities import EntityMap
from platina.core.snapshot.moves import step_scope
from platina.migrate._session import session_for
from platina.migrate.expiry import delete_batches
from platina.sql.dialects.postgresql.internal import Batch, Expiry
from tests.market.events import Measured, OrderNoted, OrderSeen, UserGreeted
from tests.market.models import Money, Order, OrderStatus, User
from tests.market.paying import note, pay, see
from tests.support.commits import key, row

MARKET: Final = seal_modules(["tests.market"])
ENTITIES: Final[EntityMap] = MARKET.entities
NOW: Final = datetime(2026, 12, 25, 10, 30, tzinfo=UTC)


def noted(order: int, text: str = "x") -> OrderNoted:
    return OrderNoted(order_id=cast(Id[Order], key(order)), note=text)


def greeted(user: int) -> UserGreeted:
    return UserGreeted(user_id=cast(Id[User], key(user)), note="hello")


def seen(order: int) -> OrderSeen:
    return OrderSeen(order_id=cast(Id[Order], key(order)))


def paying(order: int, user: int = 1) -> Bound:
    return pay.bind(order=Order.ref(key(order)), user_id=cast(Id[User], key(user)))


def noting(order: int, user: int = 1) -> Bound:
    return note.bind(order_id=cast(Id[Order], key(order)), user_id=cast(Id[User], key(user)))


def seeing(order: int) -> Bound:
    return see.bind(order_id=cast(Id[Order], key(order)))


def measured(**values: Any) -> Measured:
    given: dict[str, Any] = {
        "order_id": key(1),
        "trace": UUID(int=5),
        "count": 2**60,
        "ratio": 0.1,
        "exact": Decimal("10.50"),
        "text": '한 "줄"',
        "yes": True,
        "day": date(2026, 12, 25),
        "at": NOW,
        "status": OrderStatus.PAID,
        "price": Money(amount=Decimal("1.0"), currency="EUR"),
        "maybe": None,
    }
    return Measured(**{**given, **values})


def order(number: int, version: int = 1) -> Order:
    total = Money(amount=Decimal(5), currency="KRW")
    return row(Order, number, status=OrderStatus.PENDING, total=total, version=version)


def appended(*changes: Changes) -> AppendEvents:
    """The statement for the events of ``changes``, made in one step."""
    with step_scope():
        record = record_of(reduce(lambda a, b: a + b, changes, Changes()))
        (statement,) = plan_events(record, ENTITIES)
    return statement


def versions(statement: AppendEvents) -> list[int | None]:
    return [one.version for one in statement.rows]


def event_types(statement: AppendEvents) -> list[type[object]]:
    return [one.info.cls for one in statement.rows]


def bumped(statement: AppendEvents) -> list[tuple[str, tuple[object, ...]]]:
    """The tables and keys of the roots that the statement writes first."""
    return [(bump.entity.table, bump.keys) for bump in statement.bumps]


def payload(event: object) -> Any:
    return json.loads(payload_of(ENTITIES.event(type(event)), event))


def round_trip(event: object) -> object:
    info = ENTITIES.event(type(event))
    return event_of(info, payload_of(info, event))


def _offsets() -> st.SearchStrategy[timezone]:
    """Fixed offsets. In a zone with a clock change an hour that occurs twice equals no time of
    another zone (PEP 495), not even the same moment."""
    return st.integers(-1439, 1439).map(lambda minutes: timezone(timedelta(minutes=minutes)))


def measurements() -> st.SearchStrategy[Measured]:
    """``Measured`` with any value that its columns take; equal events have equal fields, which a
    NaN has not."""
    text = st.text(st.characters(exclude_characters="\x00", exclude_categories=("Cs",)))
    exact = st.decimals(allow_nan=False)
    fields: dict[str, Callable[[], st.SearchStrategy[Any]]] = {
        "trace": st.uuids,
        "count": st.integers,
        "ratio": lambda: st.floats(allow_nan=False),
        "exact": lambda: exact,
        "text": lambda: text,
        "yes": st.booleans,
        "day": st.dates,
        "at": lambda: st.datetimes(datetime(1, 1, 2), datetime(9999, 12, 30), timezones=_offsets()),
        "status": lambda: st.sampled_from(OrderStatus),
        "price": lambda: st.none() | st.builds(Money, amount=exact, currency=text),
        "maybe": lambda: st.none() | st.integers(),
    }
    return st.fixed_dictionaries({name: make() for name, make in fields.items()}).map(
        lambda values: measured(**values)
    )


@dataclass(frozen=True)
class Logged:
    """A row of the log. ``run`` counts the transactions from 0, in the order of their IDs."""

    run: int
    position: int
    type: str
    aggregate: str
    aggregate_id: UUID
    version: int
    payload: dict[str, Any]


def logged(dsn: str) -> list[Logged]:
    """The log in the order a consumer reads it."""
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT dense_rank() OVER (ORDER BY xid) - 1, position, type, aggregate, "
            "aggregate_id::uuid, aggregate_version, payload "
            "FROM platina_internal.event_log ORDER BY xid, seq"
        ).fetchall()
    return [Logged(*one) for one in rows]


def log_columns(dsn: str, *names: str, of: str = "") -> list[tuple[Any, ...]]:
    """Some fields of the log's rows whose event's name ends with ``of``."""
    return [
        tuple(getattr(one, name) for name in names) for one in logged(dsn) if one.type.endswith(of)
    ]


def aged_events(dsn: str, count: int) -> None:
    """Events of 40 days ago, in transactions before every later one."""
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO platina_internal.event_log (xid, type, aggregate, aggregate_id, "
            "aggregate_version, position, payload, stored_at) "
            "SELECT (n / 3)::text::xid8, 'old', 'old', %s, 0, n %% 3, '{}', "
            "now() - interval '40 days' FROM generate_series(1, %s) AS n",
            (str(key(1)), count),
        )


def places_of(dsn: str, expiry: Expiry) -> list[tuple[object, ...]]:
    """Run ``expiry``, and return where each of its batches began."""
    places: list[tuple[object, ...]] = []

    def batch(after: tuple[object, ...]) -> Batch:
        places.append(after)
        return expiry.batch(after)

    with session_for("a test", dsn) as session:
        delete_batches(session, Expiry(batch, expiry.start), "a test")
    return places


def twice(runs: int) -> list[tuple[int]]:
    """The versions of ``runs`` runs, each with two events of a root that was at version 1."""
    return [(version,) for version in range(2, runs + 2) for _ in range(2)]


def at_once(command: Callable[..., int], *arguments: object, **options: object) -> list[int]:
    """What two calls of ``command`` return that run at the same time."""
    with ThreadPoolExecutor(2) as pool:
        both = [pool.submit(command, *arguments, **options) for _ in range(2)]
        return [one.result() for one in both]
