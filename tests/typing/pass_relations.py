"""Relations infer as designed under pyright and mypy (#9 part C2, ADR-0004, ADR-0010).

``Rel[list[E]]`` is a ``Relation[O, E]`` on the class and a ``Sequence[E]`` on an instance;
``Rel[T]`` a ``RelColumn[O, T]`` and a ``T``; ``Owned[list[E]]`` an ``OwnedRelation[O, E]`` and a
``Sequence[E]``. ``owns_many`` / ``one_to_many`` take the child's key column and solve ``E`` from
it; ``many_to_one`` solves ``T`` from the ``Id[T]`` of its ``via`` column, or from the annotation
when the column is an ``int`` (an ``identity``-key target). Relations are not constructor
parameters. ``OwnedRelation.add`` returns ``AddOp[O]``, ``remove`` / ``update`` ``RelOp[O]``,
and ``Entity.set`` takes both. ``Relation`` and ``RelColumn`` are covariant in their owner;
``AddOp[O]`` is a ``RelOp[O]``; an ``OwnedRelation`` is a ``Relation``.

``Order`` is declared before ``Item``: the lambdas are forward references (design 4.2).

The lines marked "rejected at class creation" or "rejected at seal (part E)" type-check on
purpose: on the ``int`` side of ``many_to_one`` the type checkers cannot see the target entity,
so a wrong target, a column that is not an fk and a nullability mismatch are found later; on
either side they cannot see which class declares the ``via`` column, nor whether an ``Id[T]``
column is an fk at all (an entity's own key) (accepted residual gaps, design 8.2).
"""

from collections.abc import Sequence
from decimal import Decimal
from typing import assert_type

from platina import (
    Changes,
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


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()
    name: Col[str] = column()


class Show(Entity, table="shows"):
    id: Col[Id[Show]] = pk()


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    number: Col[str] = column()
    user_id: Col[Id[User]] = fk(lambda: User)
    show_id: Col[Id[Show] | None] = fk(lambda: Show, default=None)
    user: Rel[User] = many_to_one(via=lambda: Order.user_id)
    show: Rel[Show | None] = many_to_one(via=lambda: Order.show_id)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id, order_by=lambda: Item.position)
    # Rejected at seal (part E): the key of Order is not an fk; the types see Id[Order] only.
    pk_as_fk: Rel[Order] = many_to_one(via=lambda: Order.id)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    sku: Col[str] = column()
    price: Col[Decimal] = column()
    position: Col[int] = column()
    # A many_to_one over a parent_fk: the child reads its root (ADR-0010).
    order: Rel[Order] = many_to_one(via=lambda: Item.order_id)


class Post(Entity, table="posts"):
    id: Col[Id[Post]] = pk()
    comments: Rel[list[Comment]] = one_to_many(
        lambda: Comment.post_id, order_by=lambda: Comment.position
    )
    # Rejected at seal (part E): via is a column of Item, not of Post; the types do not see
    # which class declares it.
    other: Rel[Order] = many_to_one(via=lambda: Item.order_id)


class Comment(Entity, table="comments"):
    id: Col[Id[Comment]] = pk()
    post_id: Col[Id[Post]] = fk(lambda: Post)
    position: Col[int] = column()


class Category(Entity, table="categories"):
    id: Col[Id[Category]] = pk()
    parent_id: Col[Id[Category] | None] = fk(lambda: Category, default=None)
    parent: Rel[Category | None] = many_to_one(via=lambda: Category.parent_id)
    children: Rel[list[Category]] = one_to_many(lambda: Category.parent_id)


class Counter(Entity, table="counters"):
    id: Col[int] = pk(generated="identity")


class Hit(Entity, table="hits"):
    id: Col[Id[Hit]] = pk()
    counter_id: Col[int] = fk(lambda: Counter)
    maybe_counter_id: Col[int | None] = fk(lambda: Counter, default=None)
    amount: Col[int] = column()
    counter: Rel[Counter] = many_to_one(via=lambda: Hit.counter_id)
    maybe_counter: Rel[Counter | None] = many_to_one(via=lambda: Hit.maybe_counter_id)
    # The int side of many_to_one: T comes from the annotation, so the four below type-check.
    # Rejected at seal (part E): the fk targets Counter, not User.
    wrong_target: Rel[User] = many_to_one(via=lambda: Hit.counter_id)
    # Rejected at seal (part E): amount is not an fk.
    not_an_fk: Rel[Counter] = many_to_one(via=lambda: Hit.amount)
    # Rejected at seal (part E): the fk is not nullable.
    widened: Rel[Counter | None] = many_to_one(via=lambda: Hit.counter_id)
    # Rejected at class creation: many_to_one under Rel[list[...]].
    as_list: Rel[list[Counter]] = many_to_one(via=lambda: Hit.counter_id)


class Payment(Entity, table="payments"):
    id: Col[Id[Payment]] = pk()
    order_id: Col[Id[Order]] = fk(lambda: Order)


class Wide(Entity, table="wides", aggregate_root=True):
    """A child annotation wider than the target's owner type-checks (an accepted residual gap,
    design 8.2): ``Column`` is covariant in its owner, so ``E`` of ``owns_many`` / ``one_to_many``
    is only a lower bound. Each of these, declared alone, is rejected when the class is created
    (#9 part C2)."""

    id: Col[Id[Wide]] = pk()
    # Rejected at class creation: object is not an entity class.
    as_object: Owned[list[object]] = owns_many(lambda: Item.order_id)
    # Rejected at class creation: the element is a union.
    as_union: Owned[list[Item | Payment]] = owns_many(lambda: Item.order_id)
    # Rejected at class creation: Entity is the base of entities.
    as_base: Rel[list[Entity]] = one_to_many(lambda: Item.order_id)


def wide_add(payment: Payment) -> None:
    # Type-checks: the class above is rejected before this can run.
    assert_type(Wide.as_union.add(payment), AddOp[Wide])


class Base: ...


class Sub(Base): ...


class X: ...


def class_access() -> None:
    assert_type(Order.items, OwnedRelation[Order, Item])
    assert_type(Order.user, RelColumn[Order, User])
    assert_type(Order.show, RelColumn[Order, Show | None])
    assert_type(Item.order, RelColumn[Item, Order])
    assert_type(Post.comments, Relation[Post, Comment])
    assert_type(Category.parent, RelColumn[Category, Category | None])
    assert_type(Category.children, Relation[Category, Category])
    assert_type(Hit.counter, RelColumn[Hit, Counter])
    assert_type(Hit.maybe_counter, RelColumn[Hit, Counter | None])


def instance_access(order: Order, item: Item, post: Post, category: Category, hit: Hit) -> None:
    assert_type(order.items, Sequence[Item])
    assert_type(order.user, User)
    assert_type(order.show, Show | None)
    assert_type(item.order, Order)
    assert_type(post.comments, Sequence[Comment])
    assert_type(category.parent, Category | None)
    assert_type(category.children, Sequence[Category])
    assert_type(hit.counter, Counter)
    assert_type(hit.maybe_counter, Counter | None)


def constructors(user: User) -> None:
    assert_type(Order(number="A-1", user_id=user.id), Order)
    assert_type(Item(sku="S", price=Decimal(1), position=1), Item)
    assert_type(Post(), Post)
    assert_type(Category(), Category)
    assert_type(Hit(counter_id=1, amount=1), Hit)


def operations(order: Order, item: Item) -> None:
    assert_type(Order.items.add(item), AddOp[Order])
    assert_type(Order.items.add(item).ops, tuple[Op[object], ...])
    assert_type(Order.items.remove(item), RelOp[Order])
    assert_type(Order.items.update(item, Item.price.to(Decimal(1)), Item.sku.to("S")), RelOp[Order])
    assert_type(Order.items.update(item), RelOp[Order])
    assert_type(order.set(Order.items.add(item)), Changes)
    assert_type(order.set(Order.items.remove(item), Order.number.to("x")), Changes)


def relation_owner_covariant(rel: Relation[Sub, X]) -> Relation[Base, X]:
    return rel


def rel_column_owner_covariant(col: RelColumn[Sub, X]) -> RelColumn[Base, X]:
    return col


def owned_relation_is_a_relation(own: OwnedRelation[Sub, X]) -> Relation[Sub, X]:
    return own


def owned_relation_is_a_relation_of_a_base_owner(own: OwnedRelation[Sub, X]) -> Relation[Base, X]:
    return own


def add_op_is_a_rel_op(add: AddOp[Order]) -> RelOp[Order]:
    return add
