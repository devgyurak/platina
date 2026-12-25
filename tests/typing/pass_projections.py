"""``@projection`` and ``Observer`` under both checkers (#23, #31, design 4.10, 10.10)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import assert_type

from platina import (
    App,
    Col,
    ConsumerObserver,
    ConsumerReport,
    Entity,
    Id,
    Observer,
    Ops,
    Projection,
    RunReport,
    event,
    pk,
    projection,
    version_column,
)
from platina.core.changes.types import Op


class User(Entity, table="users", aggregate_root=True):
    id: Col[Id[User]] = pk()
    version: Col[int] = version_column()


@event(aggregate=lambda: Paid.user_id)
class Paid:
    user_id: Col[Id[User]]
    amount: Col[Decimal]
    at: Col[datetime]


@event(aggregate=lambda: Seen.user_id, ordered=False)
class Seen:
    user_id: Col[Id[User]]


class Spending(Entity, table="spending"):
    user_id: Col[Id[User]] = pk(generated="projection")
    total: Col[Decimal]


class Daily(Entity, table="daily"):
    day: Col[date] = pk(generated="projection")
    total: Col[Decimal]


@projection(on=Paid, into=Spending, key=Paid.user_id)
def spending(e: Paid) -> Ops[Spending]:
    return (Spending.total.add(e.amount),)


@projection(on=Paid, into=Daily, key=lambda e: e.at.date(), allow_hot_key="few payments")
def daily(e: Paid) -> Ops[Daily]:
    return (Daily.total.add(e.amount),) if e.amount else ()


@projection(on=Paid, into=Daily, key=lambda e: e.at.date(), mode="async")
def later(e: Paid) -> Ops[Daily]:
    return (Daily.total.add(e.amount),)


class Gauge:
    def consumed(self, report: ConsumerReport, /) -> None:
        assert_type(report.lag, timedelta | None)
        assert_type(report.events, int)


class Timer:
    def run_ended(self, report: RunReport, /) -> None:
        assert_type(report.seconds, float)
        assert_type(report.attempts[0].projections, tuple[str, ...])


def use(paid: Paid, timer: Timer) -> None:
    assert_type(spending, Projection[Paid, Spending])
    assert_type(spending(paid), tuple[Op[Spending], ...])
    observer: Observer = timer
    gauge: ConsumerObserver = Gauge()
    App(dsn="", modules=["shop"], plugins=[observer, timer, gauge, Gauge()])


async def consume(app: App) -> None:
    assert_type(later, Projection[Paid, Daily])
    await app.work(poll="500ms")
    await app.catch_up(timeout="5s")
    app.catch_up_sync()
