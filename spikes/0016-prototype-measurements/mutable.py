"""The sample use cases as they would be written on mutable objects of a session: the same rules,
attribute assignment and list operations instead of returned changes (throwaway)."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any


class CannotMerge(Exception): ...


class InvalidTransfer(Exception): ...


class InsufficientFunds(Exception): ...


class CouponNotApplicable(Exception): ...


class InsufficientBalance(Exception): ...


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str = "KRW"


@dataclass
class Account:
    id: Any
    balance: Money
    allow_overdraft: bool = False


@dataclass
class Leg:
    account_id: Any
    side: str
    amount: Money


@dataclass
class Transfer:
    amount: Money
    legs: list[Leg]


@dataclass
class Item:
    variant: str
    quantity: int
    price: Money
    position: int


@dataclass
class Order:
    id: Any
    status: str
    total: Money
    user_id: Any
    items: list[Item]
    version: int = 1


@dataclass
class Booking:
    id: Any
    customer_id: Any
    status: str
    total: Decimal


@dataclass
class Coupon:
    id: Any
    rate: Decimal
    active: bool = True
    usage_limit: int | None = None
    used: int = 0
    once_per_customer: bool = False
    single_use: bool = False


@dataclass
class Redemption:
    coupon_id: Any
    customer_id: Any


@dataclass
class Customer:
    id: Any
    balance: Decimal


class Session:
    def __init__(self):
        self.new, self.deleted = [], []

    def add(self, row):
        self.new.append(row)

    def delete(self, row):
        self.deleted.append(row)


def transfer(session: Session, src: Account, dst: Account, amount: Money) -> None:
    if src.id == dst.id or amount.amount <= 0:
        raise InvalidTransfer(src.id)
    if {src.balance.currency, dst.balance.currency} != {amount.currency}:
        raise InvalidTransfer(src.id)
    if not src.allow_overdraft and src.balance.amount < amount.amount:
        raise InsufficientFunds(src.id)
    session.add(
        Transfer(
            amount=amount,
            legs=[
                Leg(account_id=src.id, side="credit", amount=amount),
                Leg(account_id=dst.id, side="debit", amount=amount),
            ],
        )
    )
    src.balance = Money(src.balance.amount - amount.amount, src.balance.currency)
    dst.balance = Money(dst.balance.amount + amount.amount, dst.balance.currency)


def merge(session: Session, src: Order, dst: Order, user_id: Any) -> None:
    if src.id == dst.id or src.total.currency != dst.total.currency:
        raise CannotMerge(src.id)
    if {src.status, dst.status} != {"pending"}:
        raise CannotMerge(src.id)
    by_variant = {item.variant: item for item in dst.items}
    position = max((item.position for item in dst.items), default=-1) + 1
    for item in src.items:
        match = by_variant.get(item.variant)
        if match is not None:
            match.quantity += item.quantity
            continue
        copy = Item(
            variant=item.variant, quantity=item.quantity, price=item.price, position=position
        )
        dst.items.append(copy)
        position += 1
    if dst.user_id is None and user_id is not None:
        dst.user_id = user_id
    total = sum((item.price.amount * item.quantity for item in dst.items), Decimal(0))
    dst.total = Money(amount=total, currency=dst.total.currency)
    session.delete(src)


def apply_coupon(
    session: Session, booking: Booking, coupon: Coupon, redeemed: list[Redemption]
) -> None:
    if not coupon.active:
        raise CouponNotApplicable(coupon.id)
    if coupon.usage_limit is not None:
        if coupon.used >= coupon.usage_limit:
            raise CouponNotApplicable(coupon.id)
        coupon.used += 1
    if coupon.single_use:
        coupon.active = False
    booking.total = booking.total * (1 - coupon.rate)
    if coupon.once_per_customer:
        if redeemed:
            raise CouponNotApplicable(coupon.id)
        session.add(Redemption(coupon_id=coupon.id, customer_id=booking.customer_id))


def pay(session: Session, booking: Booking, customer: Customer) -> None:
    if customer.balance < booking.total:
        raise InsufficientBalance(customer.id)
    booking.status = "paid"
    customer.balance -= booking.total


def checkout(
    session: Session,
    booking: Booking,
    coupon: Coupon,
    customer: Customer,
    redeemed: list[Redemption],
) -> None:
    apply_coupon(session, booking, coupon, redeemed)
    pay(session, booking, customer)
