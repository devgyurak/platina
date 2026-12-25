"""Entities infer as designed under pyright and mypy (#9 part B2, ADR-0003, ADR-0004).

Class access is ``Column[Order, T]``, instance access ``T``; the constructor is keyword-only and
leaves out the generated key, ``version_column()``, server defaults and the parent key of an
owned child; an entity is hashable (``frozen_default``); the five ``Entity`` methods have their
final signatures; ``Op`` and ``Pred`` are covariant in their owner.

The accepted residual gaps (design 8.2): ``Order.ref`` takes a ``UUID``, so an ``Id[User]`` passes;
a subclass of an entity type-checks and is rejected when it is defined; two ``version_column()``
fields type-check and are rejected when the class is defined; ``Id[E]`` of a class that is not an
entity (a ``@value``, ``int``) type-checks on an entity and is a ``SealError``.
"""

from datetime import datetime
from decimal import Decimal
from typing import assert_type
from uuid import UUID

from platina import (
    Changes,
    Col,
    Column,
    Entity,
    Id,
    column,
    embedded,
    fk,
    parent_fk,
    pk,
    server_now,
    value,
    version_column,
)
from platina.core.changes.types import Op, RowSet
from platina.core.expr.pred import Pred


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()
    name: Col[str] = column()


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk(generated="uuid7")
    number: Col[str] = column(unique=True, length=20)
    note: Col[str | None] = column(default=None)
    total: Col[Money] = embedded(prefix="total_")
    user_id: Col[Id[User]] = fk(lambda: User)
    version: Col[int] = version_column()
    created_at: Col[datetime] = column(server_default=server_now())


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    sku: Col[str] = column(length=40)
    price: Col[Money] = embedded(prefix="price_")
    position: Col[int] = column()


class SubOrder(Order, table="sub_orders"):  # the accepted residual gap: rejected when defined
    label: Col[str]


class Revised(Entity, table="revised"):  # the accepted gap: rejected when defined
    id: Col[Id[Revised]] = pk()
    version: Col[int] = version_column()
    revision: Col[int] = version_column()


class Keyed(Entity, table="keyed"):  # the accepted gap: a SealError
    id: Col[Id[Keyed]] = pk()
    money_id: Col[Id[Money]]
    int_id: Col[Id[int]]


class Base: ...


class Sub(Base): ...


def entities(uid: Id[User], user: User, u: UUID, p: Pred[Order]) -> None:
    order = Order(number="A-1", total=Money(amount=Decimal(1)), user_id=uid)
    item = Item(sku="SKU-1", price=Money(amount=Decimal(1)), position=1)

    assert_type(Order.number, Column[Order, str])
    assert_type(Order.total, Column[Order, Money])
    assert_type(order.number, str)
    assert_type(order.note, str | None)
    assert_type(order.id, Id[Order])
    assert_type(order.version, int)
    assert_type(item.order_id, Id[Order])
    assert_type({order}, set[Order])

    assert_type(Order.ref(u), Order)
    assert_type(Order.stub(), Order)
    assert_type(order.set(), Changes)
    assert_type(order.delete(), Changes)
    assert_type(Order.where(p), RowSet[Order])

    assert_type(Order.ref(user.id), Order)  # the accepted residual gap: an Id[User] is a UUID


def gaps(revised: Revised, keyed: Keyed) -> None:
    assert_type(Revised.revision, Column[Revised, int])
    assert_type(revised.revision, int)
    assert_type(Keyed.money_id, Column[Keyed, Id[Money]])
    assert_type(Keyed.int_id, Column[Keyed, Id[int]])
    assert_type(keyed.money_id, Id[Money])
    assert_type(keyed.int_id, Id[int])


def op_covariant(op: Op[Sub]) -> Op[Base]:
    return op


def pred_covariant(pred: Pred[Sub]) -> Pred[Base]:
    return pred
