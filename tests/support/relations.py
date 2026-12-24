"""Declarations and builders for the relation tests of #9 part C2 (``Rel``, ``Owned``, the
relation specifiers and ``OwnedRelation.add`` / ``remove`` / ``update``).

The well-formed entities live at module level so every test shares them read-only: design 4.2's
``Order`` (declared before its child ``Item``, so the lambdas and the ``Item`` annotation are
forward references) with a many-to-one ``user``, a nullable many-to-one ``show`` and the owned
``items``; ``Item`` reads its root through a many-to-one over its ``parent_fk`` (ADR-0010);
``Item`` also embeds a ``Money`` (``total``), so an ``update`` can take an operation through
an embedded path of the child; ``Post`` / ``Comment`` (``one_to_many``); ``Category`` (a self-reference); ``Hit`` reads an
``identity``-keyed ``Counter`` through an ``int`` fk. An instance is built only inside
``installed(...)``, by a ``new_*`` builder here (``tests/support/entities.py`` says why).

The ``declare_*`` functions build one class each in a ``FreshModule`` whose source imports the
real ``Rel`` / ``Owned`` and specifiers, so a test can declare what a type checker would flag.

This module must not use ``from __future__ import annotations``: ``Entity`` rejects string
annotations.
"""

import dataclasses
import types
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from hypothesis import strategies as st

from platina import (
    Col,
    Entity,
    Id,
    Owned,
    Rel,
    UsageError,
    column,
    embedded,
    fk,
    many_to_one,
    one_to_many,
    owns_many,
    parent_fk,
    pk,
)
from platina.core.expr.refs import ColumnRef, RelationRef
from tests.support.entities import build, build_two, constant_source, declare_entity_class
from tests.support.fields import FreshModule, Money

ORDER_KEY = UUID("01890000-0000-7000-8000-0000000000c1")
ITEM_KEY = UUID("01890000-0000-7000-8000-0000000000c2")
OTHER_ITEM_KEY = UUID("01890000-0000-7000-8000-0000000000c3")
USER_KEY = UUID("01890000-0000-7000-8000-0000000000c4")


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()
    name: Col[str]


class Show(Entity, table="shows"):
    id: Col[Id[Show]] = pk()


class Order(Entity, table="orders", aggregate_root=True):
    """Design section 4.2's ``Order`` with its relations; ``Item`` is declared after it."""

    id: Col[Id[Order]] = pk()
    number: Col[str] = column(length=20)
    user_id: Col[Id[User]] = fk(lambda: User)
    show_id: Col[Id[Show] | None] = fk(lambda: Show, default=None)
    user: Rel[User] = many_to_one(via=lambda: Order.user_id)
    show: Rel[Show | None] = many_to_one(via=lambda: Order.show_id)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id, order_by=lambda: Item.position)


class Item(Entity, table="items"):
    """An owned child of ``Order`` that reads its root through its parent key (ADR-0010)."""

    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    sku: Col[str] = column(length=40)
    price: Col[Decimal]
    position: Col[int]
    total: Col[Money] = embedded(prefix="total_")
    order: Rel[Order] = many_to_one(via=lambda: Item.order_id)


class Post(Entity, table="posts"):
    id: Col[Id[Post]] = pk()
    title: Col[str]
    comments: Rel[list[Comment]] = one_to_many(
        lambda: Comment.post_id, order_by=lambda: Comment.position
    )


class Comment(Entity, table="comments"):
    id: Col[Id[Comment]] = pk()
    post_id: Col[Id[Post]] = fk(lambda: Post)
    position: Col[int]


class Category(Entity, table="categories"):
    """A self-reference: a nullable parent and the children that name it."""

    id: Col[Id[Category]] = pk()
    parent_id: Col[Id[Category] | None] = fk(lambda: Category, default=None)
    parent: Rel[Category | None] = many_to_one(via=lambda: Category.parent_id)
    children: Rel[list[Category]] = one_to_many(lambda: Category.parent_id)


class Counter(Entity, table="counters"):
    """A database ``identity`` key: a new counter has no key, so it has no hash."""

    id: Col[int] = pk(generated="identity")
    name: Col[str]


class Hit(Entity, table="hits"):
    """A many-to-one to an ``identity``-keyed entity through an ``int`` fk."""

    id: Col[Id[Hit]] = pk()
    counter_id: Col[int] = fk(lambda: Counter)
    counter: Rel[Counter] = many_to_one(via=lambda: Hit.counter_id)


class Shelf(Entity, table="shelves"):
    """A collection of rows that have no key before commit."""

    id: Col[Id[Shelf]] = pk()
    tallies: Rel[list[Tally]] = one_to_many(lambda: Tally.shelf_id)


class Tally(Entity, table="tallies"):
    """An ``identity`` key with a collection: without a key given, its marks have no parent key."""

    id: Col[int] = pk(generated="identity")
    shelf_id: Col[Id[Shelf] | None] = fk(lambda: Shelf, default=None)
    marks: Rel[list[Mark]] = one_to_many(lambda: Mark.tally_id)


class Mark(Entity, table="marks"):
    """``author_id`` may be NULL and has no default."""

    id: Col[Id[Mark]] = pk()
    tally_id: Col[int] = fk(lambda: Tally)
    author_id: Col[Id[User] | None] = fk(lambda: User)


def _later() -> Any:
    """What a lambda does whose class is not defined yet."""
    raise NameError("name 'Later' is not defined")


class Misnamed(Entity, table="misnamed"):
    """Relations whose lambdas name no key column of their own: class creation cannot see it."""

    id: Col[Id[Misnamed]] = pk()
    foreign: Rel[User] = many_to_one(via=lambda: Order.user_id)
    missing: Rel[User] = many_to_one(via=lambda: cast(Any, Order).usr_id)
    text: Rel[User] = many_to_one(via=lambda: cast(Any, "user_id"))
    undefined: Rel[User] = many_to_one(via=lambda: _later())


class Unclaimed:
    """Neither ``Entity`` nor a value: nothing claims its relation."""

    user: Rel[User] = many_to_one(via=lambda: Order.user_id)


# --------------------------------------------------------------------------- builders


def order_arguments(**extra: object) -> dict[str, object]:
    """Valid ``Order(...)`` keyword arguments plus ``extra``."""
    return {"number": "A-1", "user_id": USER_KEY, **extra}


def new_order(*, key: UUID = ORDER_KEY) -> Order:
    return build(lambda: Order(**cast(Any, order_arguments())), constant_source(key))


def two_equal_orders() -> tuple[Order, Order]:
    """Two orders built with the same key and columns."""
    return build_two(lambda: Order(**cast(Any, order_arguments())), constant_source(ORDER_KEY))


def call_order(**extra: object) -> object:
    """``Order(number=..., user_id=..., **extra)`` with an ID source installed."""
    return build(lambda: cast(Any, Order)(**order_arguments(**extra)), constant_source(ORDER_KEY))


def new_item(*, key: UUID = ITEM_KEY) -> Item:
    return build(
        lambda: Item(sku="SKU-1", price=Decimal(1), position=1, total=Money(amount=Decimal(1))),
        constant_source(key),
    )


def new_user() -> User:
    return build(lambda: User(name="u"), constant_source(USER_KEY))


def new_post() -> Post:
    return build(lambda: Post(title="t"), constant_source(ORDER_KEY))


def new_category() -> Category:
    return build(lambda: Category(), constant_source(ORDER_KEY))


def new_hit() -> Hit:
    return build(lambda: Hit(counter_id=1), constant_source(ORDER_KEY))


def new_counter() -> Counter:
    return build(lambda: Counter(name="hits"), constant_source(ORDER_KEY))


_NEW: dict[str, Callable[[], object]] = {
    "order": new_order,
    "item": new_item,
    "post": new_post,
    "category": new_category,
    "hit": new_hit,
}


def new_entity(kind: str) -> object:
    """A new entity of ``kind`` (``"order"``, ``"item"``, ``"post"``, ``"category"``, ``"hit"``)."""
    return _NEW[kind]()


def field_names(cls: type[object]) -> tuple[str, ...]:
    """The names of the dataclass fields of ``cls``, in order."""
    return tuple(field.name for field in dataclasses.fields(cast(Any, cls)))


def call_relation_op(name: str, *args: object) -> object:
    """``Order.items.<name>(*args)`` with the types erased: the run-time checks of ``add``,
    ``remove`` and ``update`` also guard untyped code."""
    return getattr(cast(Any, Order.items), name)(*args)


# --------------------------------------------------------------------------- references

_ref_owners = st.sampled_from([Order, Item, Post])
_ref_names = st.sampled_from(["items", "user"])


def relation_refs() -> st.SearchStrategy[RelationRef]:
    """Relation references over few owners and names, so equal references built from different
    objects are drawn often."""
    return st.builds(RelationRef, _ref_owners, _ref_names)


def rebuilt_relation_ref(ref: RelationRef) -> RelationRef:
    """A structurally equal copy of ``ref`` made of a new object."""
    return RelationRef(ref.owner, ref.name)


def column_ref_like(ref: RelationRef) -> ColumnRef:
    """The ``ColumnRef`` with the same owner and name as ``ref``."""
    return ColumnRef(ref.owner, ref.name)


# --------------------------------------------------------------------------- fresh modules

_HOLDER_SOURCE = """
import typing
from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated, Optional

from platina import (
    Col, Entity, Id, Owned, Rel, column, embedded, fk, many_to_one, one_to_many, owns_many,
    parent_fk, pk, value, version_column,
)


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


@value
class Money:
    amount: Col[Decimal]


class Holder(Entity, table="holders"):
    id: Col[Id[Holder]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    maybe_user_id: Col[Id[User] | None] = fk(lambda: User, default=None)
    later_id: Col[int] = fk(lambda: Later)
{body}


class Child(Entity, table="children"):
    id: Col[Id[Child]] = pk()
    holder_id: Col[Id[Holder]] = parent_fk(lambda: Holder)
    position: Col[int] = column()


class Note(Entity, table="notes"):
    id: Col[Id[Note]] = pk()
    holder_id: Col[Id[Holder]] = fk(lambda: Holder)


class Later(Entity, table="laters"):
    id: Col[int] = pk(generated="identity")
"""


def declare_holder(*body: str) -> type[object]:
    """``class Holder(Entity, ...)`` with one body line per ``body`` item after its key and three
    fks: ``user_id`` (``Id[User]``), ``maybe_user_id`` (``Id[User] | None``) and ``later_id``
    (``int``, to the ``identity``-keyed ``Later``). ``User`` and the ``@value`` ``Money`` are
    declared before ``Holder``; ``Child`` (``parent_fk`` to ``Holder``), ``Note`` (``fk`` to
    ``Holder``) and ``Later`` after it, so they are undefined while ``Holder`` is created."""
    lines = "\n".join(f"    {line}" for line in body)
    return FreshModule(_HOLDER_SOURCE.format(body=lines)).get("Holder")


_UNDEFINED_CHILD_SOURCE = """
from platina import Col, Entity, Id, Owned, owns_many, pk


class Root(Entity, table="roots"):
    id: Col[Id[Root]] = pk()
    children: Owned[list[Later]] = owns_many(lambda: Later.root_id)
"""

_LATER_CHILD = ("root_id: Col[int] = parent_fk(lambda: Root)", "name: Col[str]")


def declare_root_of_undefined_child() -> FreshModule:
    """A fresh module with ``class Root(Entity)`` whose ``children`` is ``Owned[list[Later]]``;
    ``Later`` is not defined in it (``define_later_child`` defines it)."""
    return FreshModule(_UNDEFINED_CHILD_SOURCE)


_DOTTED_CHILD_SOURCE = """
from platina import Col, Entity, Id, Owned, owns_many, pk


class Root(Entity, table="roots"):
    id: Col[Id[Root]] = pk()
    children: Owned[list[mod.Later]] = owns_many(lambda: mod.Later.root_id)
"""


def root_whose_child_module_lacks_the_child() -> Any:
    """``Root`` whose ``Owned[list[mod.Later]]`` passed class creation while ``mod`` was unbound,
    after ``mod`` is bound to an empty namespace: the annotation no longer evaluates."""
    module = FreshModule(_DOTTED_CHILD_SOURCE)
    module.define("mod", types.SimpleNamespace())
    return module.get("Root")


def root_whose_child_is_defined_as(later: object) -> Any:
    """``Root`` of a fresh module whose ``Owned[list[Later]]`` passed class creation because
    ``Later`` was undefined, after ``Later`` is defined as ``later`` (not an entity): only the
    call can tell."""
    module = declare_root_of_undefined_child()
    module.define("Later", later)
    return module.get("Root")


def define_later_child(module: FreshModule) -> object:
    """Define ``Later``, an entity, in ``module`` and return a new ``Later``."""
    later: Any = declare_entity_class("Later", *_LATER_CHILD)
    module.define("Later", later)
    return build(lambda: later(name="x"), constant_source(ITEM_KEY))


@dataclass(frozen=True, slots=True)
class LazyChild:
    """What ``add_before_and_after_defining_child`` saw on one root."""

    before: str
    """The message of the ``UsageError`` the call raised while the child was undefined, or
    ``""`` when it raised none."""
    op: object
    """The operation the same call built once the child was defined."""
    root: type[object]
    child: object


def add_before_and_after_defining_child() -> LazyChild:
    """``Root.children.add(...)`` on one ``Root`` (``declare_root_of_undefined_child``) before and
    after ``Later`` is defined in its module: a child class resolved once and kept would fail the
    second call (or pass the first)."""
    module = declare_root_of_undefined_child()
    root: Any = module.get("Root")
    try:
        root.children.add(new_item())
    except UsageError as error:
        before = str(error)
    else:
        before = ""
    child = define_later_child(module)
    return LazyChild(before=before, op=root.children.add(child), root=root, child=child)


_VALUE_SOURCE = """
from decimal import Decimal

from platina import Col, Entity, Id, Owned, Rel, many_to_one, owns_many, pk, value


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


@value
class Fielded:
    amount: Col[Decimal]
    {line}
"""


def declare_value_with_relation(line: str) -> type[object]:
    """``@value class Fielded`` with ``amount: Col[Decimal]`` and the body ``line``."""
    return FreshModule(_VALUE_SOURCE.format(line=line)).get("Fielded")


_EVENT_SOURCE = """
from decimal import Decimal

from platina import Col, Entity, Id, Owned, Rel, event, many_to_one, owns_many, pk


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


@event(aggregate=lambda: Fielded.amount)
class Fielded:
    amount: Col[Decimal]
    {line}
"""


def declare_event_with_relation(line: str) -> type[object]:
    """``@event class Fielded`` with ``amount: Col[Decimal]`` and the body ``line``."""
    return FreshModule(_EVENT_SOURCE.format(line=line)).get("Fielded")
