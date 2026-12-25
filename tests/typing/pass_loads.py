"""Load declarations as the user writes them (#14, design 4.7, ADR-0011).

Paths are covariant in their owner, so a path of ``User`` continues a nullable ``many_to_one``;
``LoadAfter[E]`` is invariant. The declarations are named values: mypy checks nothing inside
``Annotated[...]`` (spike 0002 X1).
"""

from collections.abc import Sequence
from typing import Annotated, assert_type

from platina import (
    INJECTED,
    Changes,
    Col,
    Entity,
    Finder,
    Id,
    Load,
    Now,
    Owned,
    Profile,
    Rel,
    Repository,
    RowSet,
    fk,
    many_to_one,
    one_to_many,
    owns_many,
    parent_fk,
    pk,
    usecase,
)
from platina.core.model.loads import LoadAfter, LoadFunction, LoadRecursive, LoadWhen
from platina.core.plan.paths import FilteredPath, LoadPath, NestedPath, RelationSize


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()
    roles: Rel[list[Role]] = one_to_many(lambda: Role.user_id)


class Role(Entity, table="roles"):
    id: Col[Id[Role]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    parent_id: Col[Id[Role] | None] = fk(lambda: Role)
    parent: Rel[Role | None] = many_to_one(via=lambda: Role.parent_id)
    user: Rel[User] = many_to_one(via=lambda: Role.user_id)


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User, unique=True)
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


class OrderRepo(Repository[Order]):
    by_id = Finder(Order.id)
    payable = Profile(Order.items, Order.user)
    nested = Profile(Order.items.where(Item.count > 0).load(Item.order), Order.items.count())


class WalletRepo(Repository[Wallet]):
    by_user = Finder(Wallet.user_id)


orders, wallets = OrderRepo(), WalletRepo()


def user_wallet(order: Order) -> Wallet | None:
    return wallets.by_user(order.user_id) if order.count else None


def wallet_of(order: Order) -> Wallet:
    return wallets.by_user(order.user_id)


def items_of(order: Order) -> list[Item]:
    return [Item.ref(item.id) for item in order.items]


def sequence_of(order: Order, now: Now) -> Sequence[Item]:
    return ()


def row_set(order: Order) -> RowSet[Item]:
    return Item.where(Item.count > order.count)


alone = Load()  # the row without its relations
when = Load.when(Order.count == 1, match=Wallet.user_id == Order.user_id, missing="none")
after = Load.after(user_wallet, missing="none").load(Wallet.user)
roles = Load.recursive(start=User.roles, via=Role.parent, max_depth=10)

type PointWallet = Annotated[Wallet | None, when]
type AfterWallet = Annotated[Wallet | None, after]
type RoleTree = Annotated[Sequence[Role], roles]


@usecase
def refund(
    order: Annotated[Order, orders.payable],
    user: User,
    wallet: PointWallet = INJECTED,
    again: AfterWallet = INJECTED,
    tree: RoleTree = INJECTED,
) -> Changes:
    assert_type(order, Order)
    assert_type(wallet, Wallet | None)
    assert_type(tree, Sequence[Role])
    assert_type(len(order.items), int)
    return Changes()


def bind_leaves_out_what_the_runner_fills(order: Id[Order], user: Id[User]) -> None:
    refund.bind(order=Order.ref(order), user=User.ref(user))


def paths() -> None:
    assert_type(Order.items.load(Item.order), NestedPath[Order])
    assert_type(Order.items.where(Item.count > 0), FilteredPath[Order, Item])
    assert_type(
        Order.items.where(Item.count > 0, Item.count < 9).load(Item.order), NestedPath[Order]
    )
    assert_type(Order.items.count(), RelationSize[Order])
    assert_type(User.roles.exists(), RelationSize[User])
    assert_type(Order.user.load(User.roles), NestedPath[Order])
    assert_type(Role.parent.load(Role.user.load(User.roles)), NestedPath[Role])


def declarations() -> None:
    assert_type(when, LoadWhen)
    assert_type(Load.after(user_wallet), LoadAfter[Wallet])
    assert_type(Load.after(wallet_of), LoadAfter[Wallet])
    assert_type(Load.after(items_of), LoadAfter[Item])
    assert_type(Load.after(sequence_of), LoadAfter[Item])
    assert_type(Load.after(row_set), LoadAfter[Item])
    assert_type(Load.after(row_set).load(Item.order), LoadFunction)
    assert_type(row_set(Order.stub()), RowSet[Item])
    assert_type(Load.after(items_of).load(Item.order, Item.order), LoadFunction)
    assert_type(roles, LoadRecursive)


def a_path_of_a_subtype_is_a_path_of_the_wider_type(path: LoadPath[User]) -> LoadPath[User | None]:
    return path
