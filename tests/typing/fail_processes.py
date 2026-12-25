"""Misuse of ``@process``, ``then`` and ``app.provide`` is a type error (#32, design 11.8)."""

from platina import (
    App,
    Bound,
    Changes,
    Col,
    DomainError,
    Entity,
    Id,
    ProcessContext,
    RetryLater,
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


class Mailer: ...


@usecase
def pay(order: Order) -> Changes:
    return Changes()


@process(on=Paid)  # expect-error[reportArgumentType, arg-type]
def not_async(e: Paid) -> Bound | None:
    return None


@process(on=Paid)  # expect-error[reportArgumentType, arg-type]
async def another_event(e: Sent) -> None: ...


@process(on=(Paid, Sent))  # expect-error[reportArgumentType, arg-type]
async def half(e: Paid) -> None: ...


@process(on=Paid)  # expect-error[reportArgumentType, arg-type]
async def returns_a_value(e: Paid) -> int:
    return 1


@process(on=Paid)
async def tell(e: Paid, mailer: Mailer) -> None: ...


class Wrong(DomainError, retry_later="1h"): ...  # expect-error[reportArgumentType, reportGeneralTypeIssues, arg-type]  # fmt: skip


async def misuse(app: App, paid: Paid, sent: Sent, order: Order) -> None:
    await tell(sent, Mailer())  # expect-error[reportArgumentType, arg-type]
    await tell(paid)  # expect-error[reportCallIssue, call-arg]
    then(pay)  # expect-error[reportArgumentType, arg-type]
    then(pay(order))  # expect-error[reportArgumentType, arg-type]
    process(Paid)  # expect-error[reportCallIssue, call-overload]
    process(on=Paid, retry=3)  # expect-error[reportArgumentType, reportCallIssue, call-overload]
    RetryLater(3, "1h")  # expect-error[reportCallIssue, call-arg]
    ProcessContext("k")  # expect-error[reportCallIssue, call-arg]
