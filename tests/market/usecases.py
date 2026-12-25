from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated

from platina import Changes, Id, Load, Retry, SetOp, insert, usecase
from tests.market.models import (
    Account,
    Address,
    Item,
    Leg,
    LegSide,
    Money,
    Order,
    OrderStatus,
    Transfer,
    User,
    orders,
)

MAX_ADDRESSES = 100


class CannotMerge(Exception): ...


class InvalidTransfer(Exception): ...


class InsufficientFunds(Exception): ...


class InvalidAddress(Exception): ...


class TooManyAddresses(Exception): ...


type MergeableOrder = Annotated[Order, orders.with_items]
type EditableUser = Annotated[User, Load(User.addresses)]


@usecase
def merge(src: MergeableOrder, dst: MergeableOrder, user_id: Id[User] | None) -> Changes:
    if src.id == dst.id or src.total.currency != dst.total.currency:
        raise CannotMerge(src.id)
    if {src.status, dst.status} != {OrderStatus.PENDING}:
        raise CannotMerge(src.id)
    ops: list[SetOp[Order]] = []
    by_variant = {item.variant: item for item in dst.items}
    position = max((item.position for item in dst.items), default=-1) + 1
    for item in src.items:
        match = by_variant.get(item.variant)
        if match is not None:
            ops.append(Order.items.update(match, Item.quantity.add(item.quantity)))
            continue
        copy = Item(
            variant=item.variant, quantity=item.quantity, price=item.price, position=position
        )
        ops.append(Order.items.add(copy))
        position += 1
    if dst.user_id is None and user_id is not None:
        ops.append(Order.user_id.to(user_id))
    prices = {item.variant: item.price.amount for item in (*src.items, *dst.items)}
    total = sum(
        (prices[item.variant] * item.quantity for item in (*src.items, *dst.items)), Decimal(0)
    )
    ops.append(Order.total.to(Money(amount=total, currency=dst.total.currency)))
    return dst.set(*ops) + src.delete()


@usecase(retry=Retry(max_attempts=20))
def transfer(src: Account, dst: Account, amount: Money) -> Changes:
    if src.id == dst.id or amount.amount <= 0:
        raise InvalidTransfer(src.id)
    if {src.balance.currency, dst.balance.currency} != {amount.currency}:
        raise InvalidTransfer(src.id)
    if not src.allow_overdraft and src.balance.amount < amount.amount:
        raise InsufficientFunds(src.id)
    return (
        insert(
            Transfer(amount=amount),
            Transfer.legs.add(Leg(account_id=src.id, side=LegSide.CREDIT, amount=amount)),
            Transfer.legs.add(Leg(account_id=dst.id, side=LegSide.DEBIT, amount=amount)),
        )
        + src.set(Account.balance.path(Money.amount).add(-amount.amount))
        + dst.set(Account.balance.path(Money.amount).add(amount.amount))
    )


@dataclass(frozen=True)
class AddressInput:
    line1: str
    city: str
    id: Id[Address] | None = None


@dataclass(frozen=True)
class ProfilePatch:
    first_name: str | None = None
    last_name: str | None = None
    addresses: tuple[AddressInput, ...] | None = None
    default_address: int | None = None
    """An index into ``addresses``."""


@usecase
def edit_profile(user: EditableUser, patch: ProfilePatch) -> Changes:
    ops: list[SetOp[User]] = []
    if patch.first_name is not None:
        ops.append(User.first_name.to(patch.first_name))
    if patch.last_name is not None:
        ops.append(User.last_name.to(patch.last_name))
    if patch.addresses is not None:
        ops.extend(_edited_addresses(user, patch.addresses, patch.default_address))
    return user.set(*ops)


def _edited_addresses(
    user: User, given: tuple[AddressInput, ...], default: int | None
) -> list[SetOp[User]]:
    if len(given) > MAX_ADDRESSES:
        raise TooManyAddresses(user.id)
    ops: list[SetOp[User]] = []
    current = {address.id: address for address in user.addresses}
    final: list[Id[Address]] = []
    for one in given:
        if one.id is None:
            new = Address(line1=one.line1, city=one.city)
            ops.append(User.addresses.add(new))
            final.append(new.id)
            continue
        old = current.get(one.id)
        if old is None:
            raise InvalidAddress(one.id)
        final.append(old.id)
        if (old.line1, old.city) != (one.line1, one.city):
            ops.append(
                User.addresses.update(old, Address.line1.to(one.line1), Address.city.to(one.city))
            )
    ops.extend(User.addresses.remove(old) for key, old in current.items() if key not in final)
    if default is not None:
        if not 0 <= default < len(final):
            raise InvalidAddress(user.id)
        ops.append(User.default_address_id.to(final[default]))
    elif user.default_address_id is not None and user.default_address_id not in final:
        ops.append(User.default_address_id.to(None))
    return ops
