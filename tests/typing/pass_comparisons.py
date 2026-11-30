"""Comparisons infer as designed under pyright and mypy (#9 part D, design 8.2 and 11.8).

``Column``'s six operators give ``Pred[O]`` against a value of exactly ``T`` (the typing spec's
``int`` to ``float`` promotion still applies to a ``float`` column) and ``Pred[O | O2]`` against a
column of the same value type, a difference in nullability allowed. ``== None`` / ``!= None`` give
``UseIsNull``, which is no predicate; ``is_null()`` / ``is_not_null()`` exist on a nullable column
only. ``in_(value, *values)`` takes the values one by one (a list is starred). ``Pred`` is
covariant in its owner, and a chained comparison is a ``Pred`` to both checkers. ``Column`` sets
``__hash__: None``; ``{Order.amount}`` is a checker disagreement (pyright reports
``reportUnhashable``, mypy accepts it) and is not pinned, nor is ``Order.number == s`` with
``s: str | None`` (pyright ``Pred``, mypy ``Pred | UseIsNull``).

The lines marked "rejected at the call" type-check on purpose and raise ``UsageError`` at run
time: a comparison on a field of a ``@value`` (decision 8), a ``bool`` value on an ``int`` column
(decision 1: ``bool`` is an ``int`` to the checkers), a ``datetime`` on a ``date`` column
(decision 2: ``datetime`` is a ``date`` subclass), ordering against ``None`` on a nullable column,
ordering on an enum column, a whole embedded value against a value of its class (compare a part
through its path), ``None`` among the values of ``in_`` on a nullable column (``in_`` takes
``T``, which includes ``None``; ``is_null()`` beside it), and a chained comparison (a predicate
has no truth value).
"""

# ruff: noqa: E711, E712

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import assert_type

from platina import Col, Entity, Id, column, embedded, fk, pk, server_now, value
from platina.core.changes.types import Op, RowSet
from platina.core.expr.pred import Pred, UseIsNull


class OrderStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk(generated="uuid7")
    number: Col[str] = column(unique=True, length=20)
    status: Col[OrderStatus] = column()
    total: Col[Money] = embedded(prefix="total_")
    user_id: Col[Id[User] | None] = fk(lambda: User)
    amount: Col[Decimal] = column()
    maybe_amount: Col[Decimal | None] = column()
    ratio: Col[float] = column()
    count: Col[int] = column()
    active: Col[bool] = column()
    paid_at: Col[datetime | None] = column()
    created_at: Col[datetime] = column(server_default=server_now())
    day: Col[date] = column()


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    amount: Col[Decimal] = column()


def comparisons(x: Decimal, dt: datetime | None) -> None:
    assert_type(Order.amount == x, Pred[Order])
    assert_type(Order.amount != x, Pred[Order])
    assert_type(Order.amount < x, Pred[Order])
    assert_type(Order.amount <= x, Pred[Order])
    assert_type(Order.amount > x, Pred[Order])
    assert_type(Order.amount >= x, Pred[Order])
    assert_type(Order.status == OrderStatus.PAID, Pred[Order])
    assert_type(Order.ratio >= 1, Pred[Order])
    assert_type(Order.total.path(Money.amount) >= Decimal(0), Pred[Order])
    assert_type(Order.where(Order.amount == x), RowSet[Order])
    assert_type(Order.paid_at >= dt, Pred[Order])


def column_against_column() -> None:
    assert_type(Wallet.user_id == Order.user_id, Pred[Wallet | Order])
    assert_type(Order.user_id == Wallet.user_id, Pred[Order | Wallet])
    assert_type(Order.amount == Order.maybe_amount, Pred[Order])
    assert_type(Order.maybe_amount == Order.amount, Pred[Order])
    assert_type(Order.maybe_amount >= Order.amount, Pred[Order])


def null_tests() -> None:
    assert_type(Order.paid_at.is_null(), Pred[Order])
    assert_type(Order.paid_at.is_not_null(), Pred[Order])
    assert_type(Order.paid_at == None, UseIsNull)
    assert_type(Order.paid_at != None, UseIsNull)
    assert_type(Order.number == None, UseIsNull)


def membership(skus: list[str], keys: list[Id[Order]]) -> None:
    assert_type(Order.number.in_("A", "B"), Pred[Order])
    assert_type(Order.number.in_("abc"), Pred[Order])
    assert_type(Order.number.in_(*skus), Pred[Order])
    assert_type(Order.status.in_(OrderStatus.PAID, OrderStatus.PENDING), Pred[Order])
    assert_type(Order.id.in_(*keys), Pred[Order])


def bool_column() -> None:
    assert_type(Order.where(Order.active == True), RowSet[Order])
    assert_type(Order.active == False, Pred[Order])


def covariance(p: Pred[Order]) -> Pred[object]:
    return p


def rejected_at_the_call() -> None:
    # rejected at the call: a field of a @value (decision 8)
    assert_type(Money.amount >= Decimal(1), Pred[Money])
    # rejected at the call: a bool is not an int value (decision 1)
    assert_type(Order.count == True, Pred[Order])
    assert_type(Order.count.add(True), Op[Order])
    assert_type(Order.count.to(True), Op[Order])
    # rejected at the call: a datetime is not a date value (decision 2)
    assert_type(Order.day == datetime(2026, 1, 1), Pred[Order])
    assert_type(Order.day.to(datetime(2026, 1, 1)), Op[Order])
    # rejected at the call: ordering against None on a nullable column
    assert_type(Order.paid_at >= None, Pred[Order])
    # rejected at the call: ordering on an enum column (== / != / in_ only)
    assert_type(Order.status >= OrderStatus.PAID, Pred[Order])
    # rejected at the call: a whole embedded value; compare a part through its path
    assert_type(Order.total == Money(amount=Decimal(1)), Pred[Order])
    # rejected at the call: in_() takes no None; test for NULL with is_null() beside it
    assert_type(Order.paid_at.in_(None), Pred[Order])
    # rejected at the call: a chained comparison takes a predicate's truth value
    assert_type(Decimal(0) < Order.amount < Decimal(10), Pred[Order])
