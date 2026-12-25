"""What the examples of the documents assume without showing it (#29): the rest of their shop.

``documents.py`` runs this text inside the module that the examples build up, so ``Money`` and
``Order`` are those of design section 4.2. For the checkers they are the market's.
"""

import enum
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any
from uuid import UUID

import pytest

from platina import (
    INJECTED,
    SERIALIZABLE,
    Bound,
    Changes,
    Col,
    DomainError,
    Entity,
    Finder,
    Id,
    Load,
    MovedSnapshotAccess,
    Now,
    Ops,
    ProcessContext,
    Profile,
    Rel,
    Repository,
    Retry,
    RetryLater,
    RowSet,
    chain,
    column,
    embedded,
    emit,
    event,
    fk,
    insert,
    many_to_one,
    one_to_many,
    pk,
    process,
    projection,
    raw,
    step,
    then,
    usecase,
)
from platina.testing import Add, compiled

if TYPE_CHECKING:
    from tests.market.models import Money, Order

__all__ = [  # for the examples, which import only what the text around them is about
    "INJECTED",
    "SERIALIZABLE",
    "UTC",
    "Add",
    "Annotated",
    "Bound",
    "Changes",
    "DomainError",
    "Load",
    "MovedSnapshotAccess",
    "Now",
    "Ops",
    "ProcessContext",
    "Profile",
    "Retry",
    "RetryLater",
    "RowSet",
    "Sequence",
    "chain",
    "compiled",
    "insert",
    "process",
    "projection",
    "pytest",
    "raw",
    "then",
    "timedelta",
    "usecase",
]


class OrderStatus(enum.StrEnum):
    PENDING = "pending"
    PAID = "paid"
    EXPIRED = "expired"
    REFUNDED = "refunded"


class PaymentMethod(enum.StrEnum):
    CARD = "card"
    POINT = "point"


class AlreadyPaid(Exception): ...


class InsufficientBalance(Exception): ...


class TooManyItems(Exception): ...


class OutOfStock(Exception): ...


class SeatTaken(Exception): ...


class NoRole(Exception): ...


class User(Entity, table="users", aggregate_root=True):
    id: Col[Id[User]] = pk()
    roles: Rel[list[Role]] = one_to_many(lambda: Role.user_id)


class Role(Entity, table="roles", aggregate_root=True):
    id: Col[Id[Role]] = pk()
    user_id: Col[Id[User] | None] = fk(lambda: User)
    parent_id: Col[Id[Role] | None] = fk(lambda: Role)
    parent: Rel[Role | None] = many_to_one(via=lambda: Role.parent_id)


class Wallet(Entity, table="wallets", aggregate_root=True):
    id: Col[Id[Wallet]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User, unique=True)
    balance: Col[Money] = embedded(prefix="balance_")


class Coupon(Entity, table="coupons", aggregate_root=True):
    id: Col[Id[Coupon]] = pk()
    rate: Col[Decimal]
    used: Col[bool] = column(default=False)

    def apply(self, total: Money) -> Money:
        return type(total)(amount=total.amount * (1 - self.rate), currency=total.currency)


class Tick(Entity, table="ticks", aggregate_root=True):
    id: Col[int] = pk(generated="identity")


class UserSpending(Entity, table="user_spending"):
    user_id: Col[Id[User]] = pk(generated="projection")
    total: Col[Decimal]


class DailyRevenue(Entity, table="daily_revenue"):
    day: Col[date] = pk(generated="projection")
    total: Col[Decimal]


READ_MODELS = ("UserSpending", "DailyRevenue")


class Variant(Entity, table="variants", aggregate_root=True):
    id: Col[Id[Variant]] = pk()
    sku: Col[str] = column(unique=True)
    stocks: Rel[list[Stock]] = one_to_many(lambda: Stock.variant_id)


class VariantRepo(Repository[Variant]):
    by_sku = Finder(Variant.sku)


variants = VariantRepo()


class Warehouse(Entity, table="warehouses", aggregate_root=True):
    id: Col[Id[Warehouse]] = pk()


class Stock(Entity, table="stocks", aggregate_root=True):
    id: Col[Id[Stock]] = pk()
    variant_id: Col[Id[Variant]] = fk(lambda: Variant)
    warehouse_id: Col[Id[Warehouse]] = fk(lambda: Warehouse)
    warehouse: Rel[Warehouse] = many_to_one(via=lambda: Stock.warehouse_id)


class Seat(Entity, table="seats", aggregate_root=True):
    id: Col[Id[Seat]] = pk()


class SeatHold(Entity, table="seat_holds", aggregate_root=True):
    id: Col[Id[SeatHold]] = pk()
    seat_id: Col[Id[Seat]] = fk(lambda: Seat)
    user_id: Col[Id[User]] = fk(lambda: User)
    expires_at: Col[datetime]


@step
def charge(wallet: Wallet, total: Money) -> Changes:
    return wallet.set(Wallet.balance.to(total))


@event(aggregate=lambda: PaymentRequested.order_id)
class PaymentRequested:
    order_id: Col[Id[Order]]
    payment_key: Col[str]
    amount: Col[int]


@usecase
def confirm_payment(order: Order, approval: str) -> Changes:
    return Changes()


@usecase
def cancel_order(order: Order, reason: str) -> Changes:
    return Changes()


@usecase
def issue_receipt(order: Order) -> Changes:
    return Changes()


@usecase
def request_payment(order: Order, amount: int) -> Changes:
    return emit(PaymentRequested(order_id=order.id, payment_key="a-key", amount=amount))


class PgClient:
    """A client of a payment provider, which approves no payment of nothing."""

    async def approve(self, payment_key: str, amount: int, *, idempotency_key: str) -> Any:
        return SimpleNamespace(ok=amount > 0, id="an-approval", code="nothing to pay")


PENDING, PAID = OrderStatus.PENDING, OrderStatus.PAID
NOW = datetime(2026, 11, 24, tzinfo=UTC)
midnight = datetime(2026, 11, 1, tzinfo=UTC)
user_id: Any = UUID(int=1)
order_id: Any = UUID(int=2)
wallet_id: Any = UUID(int=3)
uid = user_id
user = SimpleNamespace(id=user_id)
request_id = "the-request"


rows: dict[type[Entity], list[dict[str, Any]]] = {
    User: [{"id": user_id}],
    Wallet: [
        {
            "id": wallet_id,
            "user_id": user_id,
            "balance_amount": Decimal(5000),
            "balance_currency": "KRW",
        }
    ],
}


def an_order() -> tuple[type[Order], dict[str, Any]]:
    return Order, {
        "id": order_id,
        "number": "A-1",
        "status": "pending",
        "total_amount": Decimal(1000),
        "total_currency": "KRW",
        "user_id": user_id,
        "version": 1,
    }
