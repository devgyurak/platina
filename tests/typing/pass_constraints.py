"""Table constraints, invariants and ``.desc()`` infer as designed under pyright and mypy (#9 part
E3, design 4.2, maintainer 2026-12-01).

Design section 4.2's example type-checks as written there, ``Meta`` and ``@invariant`` included.
``Column.desc()`` gives ``Ordering[O]`` (a path's too), covariant in its owner.
``invariant(fields=...)`` keeps the type of the method it decorates. A ``Check`` over two entities
type-checks (``Pred[Order | Wallet]`` is a ``Pred[Any]``) and is rejected at seal.
``@invariant`` takes a method ``(self) -> bool``, extra parameters with defaults included.

Accepted residual gaps (maintainer, 2026-12-01): the lines marked "rejected at class creation",
"rejected at decoration" or "rejected at seal" type-check in both checkers and fail at run time -
``.desc()`` on a field of a ``@value`` / ``@event`` and on a whole embedded value (seal), a
``staticmethod`` / ``classmethod`` wrapping an ``@invariant`` function (class creation), a ``Meta``
or an ``@invariant`` method on a ``@value`` / ``@event`` (decoration), a ``Meta`` whose
``indexes`` is a list or a lone ``Index`` (class creation) - and ``dataclasses.replace`` of an
``Ordering`` raises ``TypeError``. ``copy.replace`` of an ``Ordering`` is rejected by pyright and
accepted by mypy, so it is not pinned here (as for ``Op``, design 8.2); its run-time
``TypeError`` is (``tests/unit/core/expr/test_ordering.py``).
"""

import dataclasses
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, assert_type

from platina import (
    Check,
    Col,
    Entity,
    Id,
    Index,
    Owned,
    Rel,
    column,
    embedded,
    event,
    fk,
    invariant,
    many_to_one,
    owns_many,
    parent_fk,
    pk,
    server_now,
    value,
    version_column,
)
from platina.core.expr.ordering import Ordering


class OrderStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"


class PaymentMethod(StrEnum):
    CARD = "card"
    BANK = "bank"


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


# --- design section 4.2, as written there


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk(generated="uuid7")  # default: client-side UUIDv7
    number: Col[str] = column(unique=True, length=20)
    status: Col[OrderStatus] = column(default=OrderStatus.PENDING, enum_as="text")
    paid_with: Col[PaymentMethod | None] = column(default=None)
    paid_at: Col[datetime | None] = column(default=None)
    total: Col[Money] = embedded(prefix="total_")  # total_amount, total_currency columns
    user_id: Col[Id[User]] = fk(lambda: User)
    user: Rel[User] = many_to_one(via=lambda: Order.user_id)
    items: Owned[list[Item]] = owns_many(
        lambda: Item.order_id,  # owned children (ADR-0010)
        order_by=lambda: Item.position,
    )
    version: Col[int] = version_column(trigger=True)
    created_at: Col[datetime] = column(server_default=server_now())

    class Meta:
        indexes = (Index(lambda: (Order.user_id, Order.created_at.desc())),)
        # generated as a DB CHECK constraint
        checks = (Check(lambda: Order.total.path(Money.amount) >= Decimal(0)),)

    @invariant(fields=lambda: (Order.status, Order.total))  # invariant checked only in Python
    def paid_requires_total(self) -> bool:
        return self.status is not OrderStatus.PAID or self.total.amount > 0


class Item(Entity, table="items"):  # an owned child of Order
    id: Col[Id[Item]] = pk(generated="uuid7")
    # set by Order.items.add(...), not a constructor parameter
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    sku: Col[str] = column(length=40)
    price: Col[Money] = embedded(prefix="price_")
    position: Col[int] = column()


@event(aggregate=lambda: OrderPaid.order_id)  # declares only which aggregate the event belongs to
class OrderPaid:
    order_id: Col[Id[Order]]
    user_id: Col[Id[User]]
    total: Col[Money]
    paid_at: Col[datetime]


# --- beyond the example


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    created_at: Col[datetime] = column(server_default=server_now())

    class Meta:
        indexes = (Index(lambda: (Wallet.user_id,)), Index(lambda: (Wallet.created_at.desc(),)))
        checks = (Check(lambda: Wallet.user_id == Order.user_id),)  # rejected at seal


def orderings() -> None:
    assert_type(Order.created_at.desc(), Ordering[Order])
    assert_type(Order.total.path(Money.amount).desc(), Ordering[Order])
    assert_type(Order.paid_at.desc(), Ordering[Order])


def widen_to_a_union(ordering: Ordering[Order]) -> Ordering[Order | Item]:
    return ordering


def widen_to_object(ordering: Ordering[Order]) -> Ordering[object]:
    return ordering


def invariants(order: Order) -> None:
    assert_type(order.paid_requires_total(), bool)
    assert_type(Order.paid_requires_total(order), bool)


def constraint_values() -> None:
    assert_type(Check(lambda: Order.status == OrderStatus.PAID), Check)
    assert_type(Check(lambda: Order.paid_at.is_null()), Check)
    assert_type(Check(lambda: Order.number.in_("A", "B")), Check)
    assert_type(Index(lambda: (Order.number,)), Index)
    assert_type(Index(lambda: (Order.created_at.desc(), Order.number)), Index)


class Account(Entity, table="accounts"):
    id: Col[Id[Account]] = pk()
    balance: Col[int] = column()
    total: Col[Money] = embedded(prefix="total_")

    @invariant(fields=lambda: (Account.balance,))
    def within(self, limit: int = 100) -> bool:
        return self.balance <= limit

    @staticmethod  # rejected at class creation: a staticmethod wrapping an @invariant function
    @invariant(fields=lambda: (Account.balance,))
    def static_rule(account: Any) -> bool:
        return True

    @classmethod  # rejected at class creation: a classmethod wrapping an @invariant function
    @invariant(fields=lambda: (Account.balance,))
    def class_rule(cls) -> bool:
        return True


class Malformed(Entity, table="malformed"):
    id: Col[Id[Malformed]] = pk()
    number: Col[str] = column()

    class Meta:  # rejected at class creation: indexes is a list
        indexes = [Index(lambda: (Malformed.number,))]  # noqa: RUF012 - the misuse pinned here


class Uncommaed(Entity, table="uncommaed"):
    id: Col[Id[Uncommaed]] = pk()
    number: Col[str] = column()

    class Meta:  # rejected at class creation: indexes is an Index, the trailing comma is missing
        indexes = Index(lambda: (Uncommaed.number,))


@value
class Bounded:  # rejected at decoration: a @value declares no Meta and no @invariant
    low: Col[int]

    class Meta:
        checks = (Check(lambda: Bounded.low >= 0),)

    @invariant(fields=lambda: (Bounded.low,))
    def positive(self) -> bool:
        return self.low > 0


@event(aggregate=lambda: Opened.account_id)
class Opened:  # rejected at decoration: an @event declares no Meta and no @invariant
    account_id: Col[Id[Account]]
    amount: Col[int]

    class Meta:
        indexes = (Index(lambda: (Opened.amount,)),)

    @invariant(fields=lambda: (Opened.amount,))
    def positive(self) -> bool:
        return self.amount > 0


def accepted_until_run_time(ordering: Ordering[Order]) -> None:
    assert_type(Money.amount.desc(), Ordering[Money])  # rejected at seal: a value's field
    assert_type(Opened.amount.desc(), Ordering[Opened])  # rejected at seal: an event's field
    assert_type(Order.total.desc(), Ordering[Order])  # rejected at seal: a whole embedded value
    # rejected at the call: TypeError, Ordering has no public constructor
    assert_type(dataclasses.replace(ordering, descending=False), Ordering[Order])
    assert_type(Account(balance=1, total=Money(amount=Decimal(1))).within(), bool)
