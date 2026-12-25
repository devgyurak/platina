from decimal import Decimal
from enum import Enum

from platina import (
    Check,
    Col,
    Entity,
    Id,
    Owned,
    Profile,
    Rel,
    Repository,
    column,
    embedded,
    fk,
    many_to_one,
    owns_many,
    parent_fk,
    pk,
    value,
    version_column,
)


class OrderStatus(Enum):
    PENDING = "pending"
    PAID = "paid"


class LegSide(Enum):
    DEBIT = "debit"
    CREDIT = "credit"


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class User(Entity, table="users", aggregate_root=True):
    id: Col[Id[User]] = pk()
    first_name: Col[str] = column(length=100)
    last_name: Col[str] = column(length=100)
    default_address_id: Col[Id[Address] | None] = fk(lambda: Address, default=None)
    addresses: Owned[list[Address]] = owns_many(lambda: Address.user_id)
    version: Col[int] = version_column()


class Address(Entity, table="addresses"):
    id: Col[Id[Address]] = pk()
    user_id: Col[Id[User]] = parent_fk(lambda: User)
    line1: Col[str]
    city: Col[str]


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    status: Col[OrderStatus] = column(default=OrderStatus.PENDING)
    total: Col[Money] = embedded(prefix="total_")
    user_id: Col[Id[User] | None] = fk(lambda: User, default=None)
    user: Rel[User | None] = many_to_one(via=lambda: Order.user_id)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id, order_by=lambda: Item.position)
    version: Col[int] = version_column()

    class Meta:
        checks = (Check(lambda: Order.total.path(Money.amount) >= Decimal(0)),)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    variant: Col[str]
    quantity: Col[int]
    price: Col[Money] = embedded(prefix="price_")
    position: Col[int]


class Account(Entity, table="accounts"):
    id: Col[Id[Account]] = pk()
    balance: Col[Money] = embedded(prefix="balance_")
    allow_overdraft: Col[bool] = column(default=False)


class Transfer(Entity, table="transfers", aggregate_root=True):
    id: Col[Id[Transfer]] = pk()
    amount: Col[Money] = embedded(prefix="amount_")
    legs: Owned[list[Leg]] = owns_many(lambda: Leg.transfer_id)


class Leg(Entity, table="legs"):
    id: Col[Id[Leg]] = pk()
    transfer_id: Col[Id[Transfer]] = parent_fk(lambda: Transfer)
    account_id: Col[Id[Account]] = fk(lambda: Account)
    side: Col[LegSide]
    amount: Col[Money] = embedded(prefix="amount_")


class OrderRepo(Repository[Order]):
    with_items = Profile(Order.items)


orders = OrderRepo()
