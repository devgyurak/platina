"""Column operations and the operand marker infer as designed under pyright and mypy (#9 part C1).

``.to()`` and ``.add()`` return ``Op[O]``, ``.path()`` a ``Column[O, U]`` of the root owner;
``.add()`` takes an ``int`` delta on ``int`` and ``float`` columns, a ``float`` on ``float``, a
``Decimal`` on ``Decimal`` (spike 0011 shape A). ``Column`` and ``Pred`` are ``Expr[O]`` and
``Expr[object]``; ``Expr`` is covariant; ``is_operand`` narrows to ``Expr[object]``; ``server_now()`` is a ``Node`` that ``server_default``
takes.

The lines marked "rejected at the call" type-check on purpose and raise ``UsageError`` at run
time: a ``.to()`` through a path (decision 4b, an accepted residual gap), and ``.add()`` on an
``identity`` key, an fk to one and ``version_column()``, all ``Col[int]`` (decision 4f), and
``.to()`` / ``.add()`` on a field of a ``@value`` or an ``@event``, which builds an ``Op`` of a
class that is not an entity, and three paths (accepted residual gaps, design 8.2): ``path()`` on a
value-typed field that is not embedded (an event's ``Col[Money]``), on a nullable embedded value,
and on the path to a value inside a value; and ``dataclasses.replace`` of an ``Op``, a
``TypeError`` (``Op`` has no public constructor; design 8.2).
"""

import dataclasses
from datetime import datetime
from decimal import Decimal
from typing import assert_type

from platina import (
    Changes,
    Col,
    Column,
    Entity,
    Id,
    column,
    embedded,
    event,
    fk,
    pk,
    server_now,
    value,
    version_column,
)
from platina.core.changes.types import Op
from platina.core.expr.operand import Expr, is_operand
from platina.core.expr.pred import Pred


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


class Counter(Entity, table="counters"):
    id: Col[int] = pk(generated="identity")


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk(generated="uuid7")
    number: Col[str] = column(unique=True, length=20)
    total: Col[Money] = embedded(prefix="total_")
    maybe_total: Col[Money | None] = embedded(prefix="maybe_")
    user_id: Col[Id[User]] = fk(lambda: User)
    counter_id: Col[int] = fk(lambda: Counter)
    quantity: Col[int] = column()
    ratio: Col[float] = column()
    price: Col[Decimal] = column()
    version: Col[int] = version_column()
    created_at: Col[datetime] = column(server_default=server_now())


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    balance: Col[Money] = embedded(prefix="balance_")


@event(aggregate=lambda: Counted.counter_id)
class Counted:
    counter_id: Col[int]
    amount: Col[int]
    total: Col[Money]


@value
class Outer:
    inner: Col[Money]


class Nest(Entity, table="nests"):
    id: Col[Id[Nest]] = pk()
    outer: Col[Outer] = embedded(prefix="outer_")


class Base: ...


class Sub(Base): ...


def operations(order: Order) -> None:
    assert_type(Order.total.path(Money.amount), Column[Order, Decimal])
    assert_type(Order.number.to("A-2"), Op[Order])
    assert_type(Order.total.to(Money(amount=Decimal(2))), Op[Order])
    assert_type(Wallet.balance.path(Money.amount).add(Decimal(1)), Op[Wallet])
    assert_type(Order.quantity.add(1), Op[Order])
    assert_type(Order.ratio.add(1), Op[Order])
    assert_type(Order.ratio.add(1.5), Op[Order])
    assert_type(Order.price.add(Decimal(1)), Op[Order])
    assert_type(order.set(Order.number.to("x")), Changes)


def rejected_at_the_call() -> None:
    Order.total.path(Money.amount).to(Decimal(1))  # rejected at the call (4b)
    Counter.id.add(1)  # rejected at the call: a key (4f)
    Order.counter_id.add(1)  # rejected at the call: an fk (4f)
    Order.version.add(1)  # rejected at the call: version (4f)
    assert_type(Money.amount.to(Decimal(1)), Op[Money])  # rejected at the call: a value's field
    assert_type(Money.amount.add(Decimal(1)), Op[Money])  # rejected at the call: a value's field
    assert_type(Counted.amount.to(1), Op[Counted])  # rejected at the call: an event's field
    assert_type(Counted.amount.add(1), Op[Counted])  # rejected at the call: an event's field
    # rejected at the call: not an embedded field (4a)
    assert_type(Counted.total.path(Money.amount), Column[Counted, Decimal])
    # rejected at the call: a nullable embedded value
    assert_type(Order.maybe_total.path(Money.amount), Column[Order, Decimal])
    # rejected at the call: a path of a path
    assert_type(Nest.outer.path(Outer.inner).path(Money.amount), Column[Nest, Decimal])
    # rejected at the call: TypeError, Op has no public constructor
    assert_type(dataclasses.replace(Order.number.to("A-2"), value="A-3"), Op[Order])


def column_as_owned(c: Column[Order, str]) -> Expr[Order]:
    return c


def column_as_unowned(c: Column[Order, str]) -> Expr[object]:
    return c


def path_as_owned() -> Expr[Order]:
    return Order.total.path(Money.amount)


def pred_as_owned(p: Pred[Order]) -> Expr[Order]:
    return p


def pred_as_unowned(p: Pred[Order]) -> Expr[object]:
    return p


def expr_covariant(e: Expr[Sub]) -> Expr[Base]:
    return e


def operand_narrowing(v: object) -> None:
    assert is_operand(v)
    assert_type(v, Expr[object])
