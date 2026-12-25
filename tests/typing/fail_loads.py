"""Misuse of load declarations is a type error where a receiver fixes the owner (#14, ADR-0011).

What the types cannot see - the owner of a path at the top of ``Load`` / ``Profile``, the
parameter a declaration is written on - is seal's (``tests/unit/core/model/test_seal_loads.py``).
"""

from platina import (
    Col,
    Entity,
    Id,
    Load,
    Owned,
    Profile,
    Rel,
    RowSet,
    fk,
    many_to_one,
    owns_many,
    parent_fk,
    pk,
)
from platina.core.model.loads import LoadAfter


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    user: Rel[User] = many_to_one(via=lambda: Wallet.user_id)


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    count: Col[int]
    user_id: Col[Id[User]] = fk(lambda: User)
    user: Rel[User] = many_to_one(via=lambda: Order.user_id)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    count: Col[int]
    order: Rel[Order] = many_to_one(via=lambda: Item.order_id)


def user_wallet(order: Order) -> Wallet | None:
    return None


def items_of(order: Order) -> list[Item]:
    return []


def row_set(order: Order) -> RowSet[Item]:
    return Item.where(Item.count > order.count)


def paths() -> None:
    nested = Order.items.load(Item.order)
    some = Order.items.where(Item.count > 0)
    size = Order.items.count()
    user = Order.user
    Order.items.load()  # expect-error[reportCallIssue, call-arg]
    Order.items.load(Order.user)  # expect-error[reportArgumentType, arg-type]
    Order.items.load(Item.count)  # expect-error[reportArgumentType, arg-type]
    Order.items.load(Order.items.count())  # expect-error[reportArgumentType, arg-type]
    nested.load()  # expect-error[reportUnknownMemberType, reportAttributeAccessIssue, attr-defined]
    nested.where()  # expect-error[reportUnknownMemberType, reportAttributeAccessIssue, attr-defined]
    Order.items.where()  # expect-error[reportCallIssue, call-arg]
    Order.items.where(Order.count > 0)  # expect-error[reportArgumentType, arg-type]
    some.where()  # expect-error[reportUnknownMemberType, reportAttributeAccessIssue, attr-defined]
    some.load(Order.user)  # expect-error[reportArgumentType, arg-type]
    size.load()  # expect-error[reportUnknownMemberType, reportAttributeAccessIssue, attr-defined]
    user.count()  # expect-error[reportUnknownMemberType, reportAttributeAccessIssue, attr-defined]
    Order.user.load(Order.items)  # expect-error[reportArgumentType, arg-type]


def declarations() -> None:
    after = Load.after(user_wallet).load(Wallet.user)
    one = Order.count == 1
    same = Wallet.user_id == Order.user_id
    Load(Order.count)  # expect-error[reportArgumentType, arg-type]
    Profile()  # expect-error[reportCallIssue, call-arg]
    Profile(Order.count)  # expect-error[reportArgumentType, arg-type]
    Load.when(Order.count == 1)  # expect-error[reportCallIssue, call-arg]
    Load.when(Order.count == 1, match=Wallet.user_id)  # expect-error[reportArgumentType, arg-type]
    Load.when(one, match=same, missing="no")  # expect-error[reportArgumentType, arg-type]
    Load.after(user_wallet, missing="no")  # expect-error[reportArgumentType, call-overload]
    Load.after(items_of, missing="none")  # expect-error[reportArgumentType, call-overload]
    Load.after(row_set, missing="none")  # expect-error[reportArgumentType, call-overload]
    Load.after(row_set).load(Order.user)  # expect-error[reportArgumentType, arg-type]
    RowSet()  # expect-error[reportCallIssue, call-arg]
    Load.after(user_wallet).load(Order.user)  # expect-error[reportArgumentType, arg-type]
    Load.after(user_wallet).load(Wallet.user_id)  # expect-error[reportArgumentType, arg-type]
    after.load()  # expect-error[reportUnknownMemberType, reportAttributeAccessIssue, attr-defined]
    Load.recursive(start=Order.items, via=Item.order)  # expect-error[reportCallIssue, call-arg]


def load_after_is_invariant(load: LoadAfter[Wallet]) -> LoadAfter[Wallet | Order]:
    return load  # expect-error[reportReturnType, return-value]


def load_after_is_invariant_both_ways(load: LoadAfter[Wallet | Order]) -> LoadAfter[Wallet]:
    return load  # expect-error[reportReturnType, return-value]
