"""Misuse of relations is a type error under pyright and mypy (#9 part C2).

The codes are the ones both checkers report against ``src/`` (observed with
``tools.typetests``). A relation is not a constructor
parameter and is not written through an instance; only an ``Owned`` relation has ``add`` /
``remove`` / ``update``, each taking a child of that relation, and ``update`` takes the child's
column operations only. A relation operation is not an ``Op`` and belongs to its root's
``Entity.set``. ``Rel`` / ``Owned`` are invariant in ``T``; ``Relation`` / ``RelColumn`` covariant
(never contravariant) in their owner and invariant in their second parameter; ``OwnedRelation``,
``RelOp`` and ``AddOp`` invariant in every parameter, and a ``Relation`` is not an
``OwnedRelation``. A specifier whose target, ``order_by`` or ``via`` column belongs to the wrong
entity, whose kind does not match ``Rel`` / ``Owned`` / ``Col``, or whose shape does not match the
annotation (a ``many_to_one`` over an ``Id`` fk under ``list``, a ``one_to_many`` under a
``Sequence`` or a ``tuple``), is rejected where it is assigned.

Checker disagreements the probe found are not pinned here: ``Owned[Item]`` without ``list``
(pyright is silent until a member is used, mypy reports ``misc`` on access) and ADR-0004's known
mypy gap (``rel: OwnedRelation[Transfer | Order, Item] = Order.items`` is accepted by mypy only).
The class access of a ``Rel[Any]`` also infers differently: pyright says ``Any``, mypy
``Relation[Post, Any]`` (it takes the first ``__get__`` overload); neither is an error.
"""

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from platina import (
    Col,
    Entity,
    Id,
    Owned,
    OwnedRelation,
    Rel,
    Relation,
    RelColumn,
    column,
    fk,
    many_to_one,
    one_to_many,
    owns_many,
    parent_fk,
    pk,
)
from platina.core.changes.types import AddOp, Op, RelOp
from platina.core.expr.refs import RelationRef


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


class Counter(Entity, table="counters"):
    id: Col[int] = pk(generated="identity")


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    number: Col[str] = column()
    user_id: Col[Id[User]] = fk(lambda: User)
    user: Rel[User] = many_to_one(via=lambda: Order.user_id)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id, order_by=lambda: Item.position)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    price: Col[Decimal] = column()
    position: Col[int] = column()


class Wallet(Entity, table="wallets", aggregate_root=True):
    id: Col[Id[Wallet]] = pk()
    entries: Owned[list[Entry]] = owns_many(lambda: Entry.wallet_id)


class Entry(Entity, table="entries"):
    id: Col[Id[Entry]] = pk()
    wallet_id: Col[Id[Wallet]] = parent_fk(lambda: Wallet)
    amount: Col[Decimal] = column()


class Post(Entity, table="posts"):
    id: Col[Id[Post]] = pk()
    comments: Rel[list[Comment]] = one_to_many(lambda: Comment.post_id)


class Comment(Entity, table="comments"):
    id: Col[Id[Comment]] = pk()
    post_id: Col[Id[Post]] = fk(lambda: Post)
    position: Col[int] = column()


class Payment(Entity, table="payments"):
    id: Col[Id[Payment]] = pk()
    order_id: Col[Id[Order]] = fk(lambda: Order)
    amount: Col[Decimal] = column()


# fmt: off
class Specifiers(Entity, table="specifiers"):
    id: Col[Id[Specifiers]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    coupon_user_id: Col[Id[User] | None] = fk(lambda: User, default=None)
    counter_id: Col[int | None] = fk(lambda: Counter, default=None)
    wrong_target: Owned[list[Item]] = owns_many(lambda: Payment.order_id)  # expect-error[reportAssignmentType, arg-type, return-value]: the target is a column of Payment, not of Item
    wrong_order_by: Owned[list[Item]] = owns_many(lambda: Item.order_id, order_by=lambda: Payment.amount)  # expect-error[reportAssignmentType, arg-type, return-value]: order_by is a column of Payment, not of Item
    wrong_rel_target: Rel[list[Comment]] = one_to_many(lambda: Payment.order_id)  # expect-error[reportAssignmentType, arg-type, return-value]: the target is a column of Payment, not of Comment
    wrong_rel_order_by: Rel[list[Comment]] = one_to_many(lambda: Comment.post_id, order_by=lambda: Payment.amount)  # expect-error[reportAssignmentType, arg-type, return-value]: order_by is a column of Payment, not of Comment
    one_user: Rel[User] = one_to_many(lambda: Payment.order_id)  # expect-error[reportAssignmentType, assignment]: one_to_many is a list relation
    one_item: Rel[Item] = one_to_many(lambda: Item.order_id)  # expect-error[reportAssignmentType, assignment]: one_to_many is a list relation, even of the right entity
    owned_under_rel: Rel[list[Item]] = owns_many(lambda: Item.order_id)  # expect-error[reportAssignmentType, assignment]: owns_many is declared Owned[list[...]]
    rel_under_owned: Owned[list[Payment]] = one_to_many(lambda: Payment.order_id)  # expect-error[reportAssignmentType, assignment]: one_to_many is declared Rel[list[...]]
    col_relation: Col[int] = many_to_one(via=lambda: Specifiers.user_id)  # expect-error[reportAssignmentType, assignment]: a relation specifier under Col
    rel_column: Rel[User] = column()  # expect-error[reportAssignmentType, reportUnknownVariableType, assignment]: a column specifier under Rel
    nullable_fk: Rel[User] = many_to_one(via=lambda: Specifiers.coupon_user_id)  # expect-error[reportAssignmentType, assignment]: a nullable fk is Rel[User | None]
    other_entity: Rel[Payment] = many_to_one(via=lambda: Specifiers.user_id)  # expect-error[reportAssignmentType, arg-type, return-value]: the fk targets User, not Payment
    own_key: Rel[User] = many_to_one(via=lambda: Specifiers.id)  # expect-error[reportAssignmentType, arg-type, return-value]: the key is an Id of Specifiers, not of User
    nullable_int_fk: Rel[Counter] = many_to_one(via=lambda: Specifiers.counter_id)  # expect-error[reportAssignmentType, assignment]: a nullable int fk is Rel[Counter | None]
    m2o_under_owned_list: Owned[list[User]] = many_to_one(via=lambda: Specifiers.user_id)  # expect-error[reportAssignmentType, assignment]: many_to_one is declared Rel[...]
    m2o_under_owned: Owned[User] = many_to_one(via=lambda: Specifiers.user_id)  # expect-error[reportAssignmentType, assignment]: many_to_one is declared Rel[...]
    column_under_owned: Owned[list[User]] = column()  # expect-error[reportAssignmentType, reportUnknownVariableType, assignment]: a column specifier under Owned
    owned_under_col: Col[int] = owns_many(lambda: Item.order_id)  # expect-error[reportAssignmentType, assignment]: a relation specifier under Col
    m2o_as_list: Rel[list[User]] = many_to_one(via=lambda: Specifiers.user_id)  # expect-error[reportAssignmentType, arg-type, return-value]: an Id fk solves T, and a many_to_one is one row
    comment_sequence: Rel[Sequence[Comment]] = one_to_many(lambda: Comment.post_id)  # expect-error[reportAssignmentType, assignment]: one_to_many is Rel[list[...]], not a Sequence
    comment_tuple: Rel[tuple[Comment, ...]] = one_to_many(lambda: Comment.post_id)  # expect-error[reportAssignmentType, assignment]: one_to_many is Rel[list[...]], not a tuple
# fmt: on


class Base: ...


class Sub(Base): ...


class X: ...


def place(*ops: Op[Order]) -> None: ...


def constructors(user: User) -> None:
    # fmt: off
    Order(number="A-1", user_id=user.id, items=[])  # expect-error[reportCallIssue, call-arg]: a relation is not a constructor parameter
    Order(number="A-1", user_id=user.id, user=user)  # expect-error[reportCallIssue, call-arg]: a many-to-one is not a constructor parameter
    # fmt: on


def instance_writes(order: Order, user: User) -> None:
    # fmt: off
    order.items = []  # expect-error[reportAttributeAccessIssue, misc, arg-type]: an entity is immutable, relations included
    order.user = user  # expect-error[reportAttributeAccessIssue, misc, arg-type]: an entity is immutable, relations included
    # fmt: on


def operations(
    order: Order, item: Item, user: User, entry: Entry, comment: Comment, wallet: Wallet
) -> None:
    # fmt: off
    Post.comments.add(comment)  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, attr-defined]: only an owned relation has add
    Order.items.add(user)  # expect-error[reportArgumentType, arg-type]: a User is not an Item
    Order.items.remove(user)  # expect-error[reportArgumentType, arg-type]: a User is not an Item
    Order.items.update(user)  # expect-error[reportArgumentType, arg-type]: a User is not an Item
    Order.items.update(item, Order.number.to("x"))  # expect-error[reportArgumentType, arg-type]: an op of the root, not of the child
    Order.items.update(item, Entry.amount.to(Decimal(1)))  # expect-error[reportArgumentType, arg-type]: an op of another entity
    Order.items.update(item, Order.items.remove(item))  # expect-error[reportArgumentType, arg-type]: a relation op is not a column op
    order.set(Wallet.entries.add(entry))  # expect-error[reportArgumentType, arg-type]: another root's relation op
    wallet.set(Order.items.add(item))  # expect-error[reportArgumentType, arg-type]: an Order relation op on a Wallet
    place(Order.items.remove(item))  # expect-error[reportArgumentType, arg-type]: a RelOp is not an Op
    place(Order.items.add(item))  # expect-error[reportArgumentType, arg-type]: an AddOp is not an Op
    # fmt: on


def construct_rel_op(ref: RelationRef, item: Item) -> None:
    # fmt: off
    RelOp()  # expect-error[reportCallIssue, call-arg]: RelOp has no public constructor
    RelOp(ref, "add", item, ())  # expect-error[reportCallIssue, arg-type, call-arg]: RelOp has no public constructor
    AddOp()  # expect-error[reportCallIssue, call-arg]: AddOp has no public constructor
    AddOp(ref, "add", item, ())  # expect-error[reportCallIssue, arg-type, call-arg]: AddOp has no public constructor
    # fmt: on


def variance(
    own: OwnedRelation[Sub, X],
    own_e: OwnedRelation[Base, Sub],
    rel: Relation[Base, Sub],
    col: RelColumn[Base, Sub],
    add_order: AddOp[Order],
    add_wallet: AddOp[Wallet],
    add_sub: AddOp[Sub],
    add_base: AddOp[Base],
    relop: RelOp[Order],
    relop_sub: RelOp[Sub],
    rel_base_x: Relation[Base, X],
    col_base_x: RelColumn[Base, X],
    rel_x_base: Relation[X, Base],
    col_x_base: RelColumn[X, Base],
    own_x_base: OwnedRelation[X, Base],
    own_base_x: OwnedRelation[Base, X],
    rel_sub_x: Relation[Sub, X],
) -> tuple[object, ...]:
    # fmt: off
    a: OwnedRelation[Base, X] = own  # expect-error[reportAssignmentType, assignment]: OwnedRelation is invariant in its owner
    b: OwnedRelation[Base, Base] = own_e  # expect-error[reportAssignmentType, assignment]: OwnedRelation is invariant in E
    c: Relation[Base, Base] = rel  # expect-error[reportAssignmentType, assignment]: Relation is invariant in E
    d: RelColumn[Base, Base] = col  # expect-error[reportAssignmentType, assignment]: RelColumn is invariant in T
    e: AddOp[Order] = add_wallet  # expect-error[reportAssignmentType, assignment]: an AddOp of Wallet is not one of Order
    f: AddOp[Base] = add_sub  # expect-error[reportAssignmentType, assignment]: AddOp is invariant, not covariant
    g: AddOp[Sub] = add_base  # expect-error[reportAssignmentType, assignment]: AddOp is invariant, not contravariant
    h: RelOp[Base] = add_sub  # expect-error[reportAssignmentType, assignment]: an AddOp[Sub] is a RelOp[Sub] only
    i: AddOp[Order] = relop  # expect-error[reportAssignmentType, assignment]: a RelOp is not an AddOp
    j: Op[Any] = add_order  # expect-error[reportAssignmentType, assignment]: an AddOp is not an Op
    k: RelOp[Base] = relop_sub  # expect-error[reportAssignmentType, assignment]: RelOp is invariant
    l_: Relation[Sub, X] = rel_base_x  # expect-error[reportAssignmentType, assignment]: Relation is covariant in its owner, not contravariant
    m: RelColumn[Sub, X] = col_base_x  # expect-error[reportAssignmentType, assignment]: RelColumn is covariant in its owner, not contravariant
    n: Relation[X, Sub] = rel_x_base  # expect-error[reportAssignmentType, assignment]: Relation is invariant in E, not contravariant
    o: RelColumn[X, Sub] = col_x_base  # expect-error[reportAssignmentType, assignment]: RelColumn is invariant in T, not contravariant
    p: OwnedRelation[X, Sub] = own_x_base  # expect-error[reportAssignmentType, assignment]: OwnedRelation is invariant in E, not contravariant
    q: OwnedRelation[Sub, X] = own_base_x  # expect-error[reportAssignmentType, assignment]: OwnedRelation is invariant in its owner, not contravariant
    r: OwnedRelation[Sub, X] = rel_sub_x  # expect-error[reportAssignmentType, assignment]: a Relation has no add / remove / update
    # fmt: on
    return (a, b, c, d, e, f, g, h, i, j, k, l_, m, n, o, p, q, r)


def descriptor_invariance(
    rel_sub: Rel[Sub],
    rel_base: Rel[Base],
    owned_sub: Owned[list[Sub]],
    owned_base: Owned[list[Base]],
) -> tuple[object, ...]:
    # fmt: off
    a: Rel[Base] = rel_sub  # expect-error[reportAssignmentType, assignment]: Rel is invariant, not covariant
    b: Rel[Sub] = rel_base  # expect-error[reportAssignmentType, assignment]: Rel is invariant, not contravariant
    c: Owned[list[Base]] = owned_sub  # expect-error[reportAssignmentType, assignment]: Owned is invariant, not covariant
    d: Owned[list[Sub]] = owned_base  # expect-error[reportAssignmentType, assignment]: Owned is invariant, not contravariant
    # fmt: on
    return (a, b, c, d)
