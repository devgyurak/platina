"""The write verbs, ``+``, ``@step`` and ``chain`` infer as designed under pyright and mypy (#13).

``chain(a, b)`` gives back the entity types (TypeVarTuple), ``c.run`` checks a step's arguments
(ParamSpec), and a list that collects column and relation operations for one ``.set`` is annotated
``list[SetOp[Order]]`` (ADR-0010 proposal 8).
"""

from collections.abc import Sequence
from typing import assert_type

from platina import (
    Changes,
    Col,
    Entity,
    Id,
    Owned,
    SetOp,
    StepResult,
    chain,
    emit,
    event,
    insert,
    owns_many,
    parent_fk,
    pk,
    step,
)


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    count: Col[int]
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    count: Col[int]


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    balance: Col[int]


@event(aggregate=lambda: OrderPaid.order_id)
class OrderPaid:
    order_id: Col[Id[Order]]


@step
def pay(order: Order, wallet: Wallet, *, fee: int = 0) -> Changes:
    ops: list[SetOp[Order]] = [Order.count.to(1)]
    ops.append(Order.items.add(Item(count=1)))
    return (
        order.set(*ops) + wallet.set(Wallet.balance.add(-fee)) + emit(OrderPaid(order_id=order.id))
    )


@step
def checkout(order: Order, wallet: Wallet, coupon: Wallet | None) -> Changes:
    with chain(order, wallet, coupon) as (c, order, wallet, coupon):
        assert_type(order, Order)
        assert_type(wallet, Wallet)
        assert_type(coupon, Wallet | None)
        assert_type(c.run(pay, order, wallet), object)
        c.run(pay, order, wallet, fee=2)
        assert_type(c.original(order), Order)
        assert_type(c.changes, Changes)
    return c.changes


def results(order: Order, wallet: Wallet) -> None:
    result = pay(order, wallet, fee=1)
    assert_type(result, StepResult)
    assert_type(result.value, object)
    assert_type(Changes().returning(order.id), Changes)
    assert_type(result.events, Sequence[object])


def inserts(order: Order, item: Item) -> None:
    assert_type(insert(order), Changes)
    assert_type(insert(order, Order.items.add(item), Order.items.add(item)), Changes)
    assert_type(Changes() + insert(order), Changes)


def not_stopped_by_types(order: Order, wallet: Wallet, item: Item) -> None:
    """Every call here is a ``UsageError`` when it runs (design 8.2, "What the type checkers do
    not stop")."""
    emit(1)
    emit(order)
    emit(OrderPaid)
    insert(1)
    insert(OrderPaid(order_id=order.id))
    insert(item)
    with chain(1, order) as (c, number, view):
        assert_type(number, int)
        c.original(1)
        c.original(wallet)
        view.set(Order.count.to(1))
        view.delete()
        insert(view)
    c.run(pay, view, wallet)
