"""``@usecase`` keeps the function's signature for ``bind`` and the direct call (#94, design 4.5)."""

from datetime import datetime
from typing import assert_type

from platina import (
    INJECTED,
    REPEATABLE_READ,
    Bound,
    Changes,
    Col,
    Entity,
    Finder,
    Id,
    Now,
    Repository,
    Retry,
    StepResult,
    Usecase,
    chain,
    column,
    pk,
    usecase,
)


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    number: Col[str] = column(unique=True)
    paid_at: Col[datetime | None] = column(default=None)


class OrderRepo(Repository[Order]):
    by_number = Finder(Order.number)


@usecase
def pay(order: Order, note: str = "", *, now: Now = INJECTED) -> Changes:
    assert_type(now, datetime)
    return order.set(Order.paid_at.to(now))


@usecase(isolation=REPEATABLE_READ, retry=Retry(max_attempts=2, on_unique=True), timeout="2s")
def cancel(order: Order) -> Changes:
    return order.set(Order.paid_at.to(None))


@usecase
def pay_and_cancel(order: Order, now: Now = INJECTED) -> Changes:
    with chain(order) as (c, order):
        c.run(pay, order, now=now)
        c.run(cancel, order)
    return c.changes


def binds(key: Id[Order], orders: OrderRepo) -> None:
    assert_type(pay.bind(Order.ref(key)), Bound)
    assert_type(pay.bind(order=orders.by_number("A-1"), note="x"), Bound)
    assert_type(cancel.bind(order=Order.ref(key)), Bound)


def calls(order: Order, now: datetime) -> None:
    assert_type(pay(order, now=now), StepResult)
    assert_type(cancel(order), StepResult)


def signatures(order: Order) -> None:
    declared: Usecase[[Order]] = cancel
    assert_type(declared(order), StepResult)
