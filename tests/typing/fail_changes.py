"""Misuse of ``+``, ``insert``, ``@step`` and ``c.run`` is a type error under pyright and mypy (#13)."""

from platina import (
    Changes,
    Col,
    Entity,
    Id,
    Owned,
    StepResult,
    chain,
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


@step
def pay(order: Order, wallet: Wallet) -> Changes:
    return order.set(Order.count.to(1)) + wallet.set(Wallet.balance.to(1))


def plain(order: Order) -> Changes:
    return order.set()


def misuse(order: Order, wallet: Wallet, item: Item, result: StepResult) -> None:
    result + result  # expect-error[reportOperatorIssue, reportUnusedExpression, operator]
    order.set() + result  # expect-error[reportOperatorIssue, reportUnusedExpression, operator]
    order.set(Wallet.balance.to(1))  # expect-error[reportArgumentType, arg-type]
    insert(order, Order.count.to(1))  # expect-error[reportArgumentType, arg-type]
    insert(order, Order.items.remove(item))  # expect-error[reportArgumentType, arg-type]
    insert(wallet, Order.items.add(item))  # expect-error[reportArgumentType, misc]
    with chain(order, wallet) as (c, order, wallet):
        c.run(pay, order)  # expect-error[reportCallIssue, call-arg]
        c.run(pay, wallet, order)  # expect-error[reportArgumentType, arg-type]
        c.run(plain, order)  # expect-error[reportArgumentType, arg-type]


class Pricing:
    @step
    def rename(self, order: Order) -> Changes:
        return order.set()


def step_on_a_method(order: Order) -> None:
    Pricing().rename(order)  # expect-error[reportCallIssue, call-arg, arg-type]


@step  # expect-error[reportArgumentType, arg-type]
def returns_nothing(order: Order) -> None:
    order.set()
