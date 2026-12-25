"""``@process``, ``then`` and ``app.provide`` under both checkers (#32, design 4.10)."""

from collections.abc import AsyncGenerator, Awaitable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Protocol, assert_type

from platina import (
    App,
    Bound,
    Changes,
    Col,
    DomainError,
    Entity,
    Id,
    JobObserver,
    JobReport,
    Process,
    ProcessContext,
    RetryLater,
    emit,
    event,
    pk,
    process,
    then,
    usecase,
    version_column,
)


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    version: Col[int] = version_column()


@event(aggregate=lambda: Paid.order_id)
class Paid:
    order_id: Col[Id[Order]]


@event(aggregate=lambda: Sent.order_id)
class Sent:
    order_id: Col[Id[Order]]
    by: Col[str]


class Busy(DomainError, retry_later=RetryLater(max_attempts=5, within="1h")): ...


class Refused(DomainError): ...


class Mailer:
    async def send(self, order: Id[Order]) -> str:
        raise NotImplementedError


class Clock(Protocol):
    def today(self) -> str: ...


class Smtp(Mailer):
    async def send(self, order: Id[Order]) -> str:
        return str(order)


@asynccontextmanager
async def smtp() -> AsyncGenerator[Smtp]:
    yield Smtp()


@usecase
def mark(order: Order, by: str) -> Changes:
    if not by:
        raise Refused(order.id)
    return Changes()


@usecase
def pay(order: Order) -> Changes:
    bound = mark.bind(order=Order.ref(order.id), by="mail")
    assert_type(then(bound), Changes)
    return emit(Paid(order_id=order.id)) + then(bound)


@process(on=Paid)
async def tell(e: Paid, mailer: Mailer) -> Bound:
    return mark.bind(order=Order.ref(e.order_id), by=await mailer.send(e.order_id))


@process(on=(Paid, Sent), timeout="5s", retry=RetryLater(max_attempts=3, within="1h"))
async def follow(e: Paid | Sent, ctx: ProcessContext, *, clock: Clock) -> Bound | None:
    assert_type(ctx.idempotency_key, str)
    assert_type(ctx.attempt, int)
    if isinstance(e, Sent):
        assert_type(e.by, str)
    return None


@process(on=Sent)
async def quiet(e: Sent) -> None: ...


class Gauge:
    def job_ended(self, report: JobReport, /) -> None:
        assert_type(report.wait, timedelta)
        assert_type(report.error, Exception | None)


async def use(paid: Paid, sent: Sent, app: App, clock: Clock) -> None:
    assert_type(tell(paid, Smtp()), Awaitable[Bound | None])
    await follow(sent, ProcessContext(idempotency_key="k"), clock=clock)
    watcher: JobObserver = Gauge()
    App(dsn="", modules=["shop"], plugins=[watcher, Gauge()])
    app.provide(Mailer, Smtp)
    app.provide(Mailer, smtp)
    app.provide(Smtp, lambda: Smtp())
    await app.work(poll="1s", jobs=20)


declared: tuple[Process[Paid, [Mailer]], ...] = (tell,)
