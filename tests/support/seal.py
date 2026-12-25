"""Declarations and builders for the registry and seal tests of #9 part E2 (ADR-0014).

Every declaration a test seals is source text executed in a module of its own
(:func:`build_module`), so each test gets its own classes: seal reads classes and the registry is
built per test, and the suite runs each unit test on 8 threads at once. A module built here is
never put in ``sys.modules`` (process-wide state); its classes' ``__module__`` is the name it was
built with, and its lambdas' ``co_filename`` the file name it was compiled with, so a test can
pin the ``SourceLocation`` seal derives from both.

The ``*_module`` builders put one body line per argument into a fixed template: ``thing_module``
(field checks on an entity), ``order_module`` (relations), ``value_module``, ``event_module``;
each ``*_source`` returns the text its module is built from, for ``line_of``. Upper-case
constants are source fragments to pass as ``after``. ``newtype_key_module`` and
``skipped_base_module`` each need classes of their own shape; ``registry_of_names`` calls the
``Registry`` constructor directly. ``shop_module`` is design section 4.2's example without
``Meta`` / ``@invariant`` (E3).
``OWNERSHIP`` holds one whole source per ownership rule of ADR-0010 (O1-O8): each needs classes
of its own shape.

This module must not use ``from __future__ import annotations``: the declarations reject string
annotations (the sources executed here do not use it either).
"""

import types
from collections.abc import Iterable, Mapping

from platina.core.model.registry import Registry, collect
from platina.core.model.seal import seal_entities
from platina.core.schema.entities import EntityMap

MODULE = "shop.models"
"""The module name a builder gives its module unless told otherwise."""

HEADER = """
import enum
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum, IntEnum, StrEnum
from typing import Annotated, Literal
from uuid import UUID

from platina import (
    Col, Entity, Id, Owned, Rel, column, embedded, event, fk, many_to_one, one_to_many,
    owns_many, parent_fk, pk, server_now, value, version_column,
)


def interrupt():
    raise KeyboardInterrupt
"""
"""The imports every source starts with, and ``interrupt()``, which a lambda calls to raise a
``KeyboardInterrupt`` (a lambda cannot ``raise``)."""


def build_module(
    source: str,
    *,
    name: str = MODULE,
    file: str = "<string>",
    namespace: Mapping[str, object] | None = None,
) -> types.ModuleType:
    """A module named ``name`` holding what ``source`` defines, compiled as the file ``file``.
    ``namespace`` is bound in it before the source runs (a re-exported class)."""
    module = types.ModuleType(name)
    module.__dict__.update(namespace or {})
    exec(compile(source, file, "exec"), module.__dict__)
    return module


def seal_modules(*modules: types.ModuleType) -> EntityMap:
    """``seal_entities(collect(modules))``."""
    return seal_entities(collect(modules))


def seal_classes(*classes: type) -> EntityMap:
    """``seal_entities(Registry.of(*classes))``."""
    return seal_entities(Registry.of(*classes))


def entity_classes(sealed: EntityMap) -> tuple[type[object], ...]:
    """The class of each entity of ``sealed``, in order."""
    return tuple(info.cls for info in sealed.entities)


def table_shapes(sealed: EntityMap) -> tuple[tuple[str, bool, str], ...]:
    """``(table, aggregate_root, key)`` of each entity of ``sealed``, in order."""
    return tuple((info.table, info.aggregate_root, info.key) for info in sealed.entities)


def line_of(source: str, needle: str) -> int:
    """The 1-based line of ``source`` on which ``needle`` first appears."""
    return next(
        number for number, line in enumerate(source.splitlines(), start=1) if needle in line
    )


def indented(lines: Iterable[str]) -> str:
    return "\n".join(f"    {line}" for line in lines)


# --------------------------------------------------------------------------- field checks

BASE = """
class Status(StrEnum):
    OPEN = "open"


class Level(IntEnum):
    LOW = 1


class Hollow(Enum):
    pass


class Box[T]:
    pass


class Helper:
    pass


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()
    name: Col[str]


class Counter(Entity, table="counters"):
    id: Col[int] = pk(generated="identity")


class Root(Entity, table="roots", aggregate_root=True):
    id: Col[Id[Root]] = pk()
    version: Col[int] = version_column()
{root}
"""
"""Declared before every ``Thing``: enums with and without a column type, a generic ``Box``, a
plain class, the ``@value`` ``Money``, ``User`` (uuid7 key), ``Counter`` (identity key) and the
aggregate root ``Root``, whose extra lines are ``root``."""

_THING = """
class Thing(Entity, table="{table}"):
    {key}
{body}
"""

THING_KEY = "id: Col[Id[Thing]] = pk()"

OWNS_THINGS = "things: Owned[list[Thing]] = owns_many(lambda: Thing.root_id)"
"""A ``Root`` line that owns ``Thing`` through ``Thing.root_id``."""

NOTE = """
class Note(Entity, table="notes"):
    id: Col[Id[Note]] = pk()
    thing_id: Col[Id[Thing]] = fk(lambda: Thing)
    position: Col[int]
"""
"""An entity after ``Thing`` whose fk points to it (``Thing``'s ``one_to_many`` target)."""


def thing_source(
    *lines: str,
    key: str = THING_KEY,
    table: str = "things",
    root: Iterable[str] = (),
    after: str = "",
) -> str:
    """The source of ``thing_module``."""
    thing = _THING.format(table=table, key=key, body=indented(lines))
    return HEADER + BASE.format(root=indented(root)) + thing + after


def thing_module(
    *lines: str,
    key: str = THING_KEY,
    table: str = "things",
    root: Iterable[str] = (),
    after: str = "",
    name: str = MODULE,
    file: str = "<string>",
) -> types.ModuleType:
    """``class Thing(Entity, table=<table>)`` with its key line ``key`` and one body line per
    ``lines`` item, after ``BASE`` (``root`` adds lines to ``Root``) and before ``after``."""
    source = thing_source(*lines, key=key, table=table, root=root, after=after)
    return build_module(source, name=name, file=file)


SPAN = """


@value
class Span:
    min: Col[int]
    max: Col[int]
"""
"""A value whose field names make PostgreSQL system column names under the prefix ``x``."""


# --------------------------------------------------------------------------- annotations

LATER_BOX = """
class Thing(Entity, table="things"):
    id: Col[Id[Thing]] = pk()
    inner: Col[Box["Later"]]


class Box[T]:
    pass
"""
"""#9 comment 7276136550: ``Col[Box["Later"]]`` with ``Box`` defined after the class, so class
creation cannot see the quote."""


def later_box_module() -> types.ModuleType:
    return build_module(HEADER + LATER_BOX)


QUOTED_ALIAS = """
type QB = Annotated["int", 7]


class Thing(Entity, table="things"):
    id: Col[Id[Thing]] = pk()
    inner: Col[QB]
"""
"""#9 comment 7276136550: the quote is inside a ``type`` alias's value."""


def quoted_alias_module() -> types.ModuleType:
    return build_module(HEADER + QUOTED_ALIAS)


WRAP = """


class Wrap[T]:
    pass
"""
"""A generic class to define after a class whose annotation subscripts it with a quote."""

_ALIASED_THING = """
type {alias} = {value}


class Thing(Entity, table="things"):
    id: Col[Id[Thing]] = pk()
    inner: Col[{alias}]
"""


def aliased_thing_module(alias: str, value: str) -> types.ModuleType:
    """``type <alias> = <value>`` and ``Thing.inner: Col[<alias>]``."""
    return build_module(HEADER + _ALIASED_THING.format(alias=alias, value=value))


# --------------------------------------------------------------------------- relations

_ORDERS = """
class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    number: Col[str]
    user_id: Col[Id[User]] = fk(lambda: User)
    maybe_user_id: Col[Id[User] | None] = fk(lambda: User, default=None)
    counter_id: Col[int] = fk(lambda: Counter)
    maybe_counter_id: Col[int | None] = fk(lambda: Counter, default=None)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id, order_by=lambda: Item.position)
{body}


class Payment(Entity, table="payments"):
    id: Col[Id[Payment]] = pk()
    order_id: Col[Id[Order]] = fk(lambda: Order)
    user_id: Col[Id[User]] = fk(lambda: User)
    position: Col[int]
    amount: Col[Money] = embedded(prefix="amount_")


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    position: Col[int]
    order: Rel[Order] = many_to_one(via=lambda: Item.order_id)


class Cart(Entity, table="carts", aggregate_root=True):
    id: Col[Id[Cart]] = pk()
    lines: Owned[list[Line]] = owns_many(lambda: Line.cart_id)


class Line(Entity, table="lines"):
    id: Col[Id[Line]] = pk()
    cart_id: Col[Id[Cart]] = parent_fk(lambda: Cart)
"""
"""``Order`` (an aggregate root with a plain column, a key and a nullable key to ``User`` and to
the identity-keyed ``Counter``, and the owned ``items``), ``Payment`` (fks to ``Order`` and
``User``, an embedded ``Money``), ``Item`` (owned by ``Order``, reading it through a
``many_to_one`` over its parent key) and ``Cart`` / ``Line`` (a second aggregate)."""


def order_source(*lines: str) -> str:
    """The source of ``order_module``."""
    return HEADER + BASE.format(root="") + _ORDERS.format(body=indented(lines))


def order_module(*lines: str) -> types.ModuleType:
    """``BASE``'s classes, then ``Order`` with one more body line per ``lines`` item and the
    classes of ``_ORDERS`` after it."""
    return build_module(order_source(*lines))


VERSIONED = """


class Versioned(Entity, table="versioned"):
    id: Col[Id[Versioned]] = pk()
    v: Col[int] = version_column()
"""
"""An entity with a version column, to define after a class whose relation names it."""

OBJECTS = """


class Boom:
    def __getattr__(self, name):
        raise RuntimeError("boom")


class Unprintable:
    def __repr__(self):
        raise ValueError("no repr")
"""
"""Classes whose instances a lambda returns or ``Annotated`` metadata holds: ``Boom`` raises
``RuntimeError`` on any missing attribute, ``Unprintable`` on ``repr``."""

VERSION_NO = """


from typing import NewType

VersionNo = NewType("VersionNo", int)
"""
"""``VersionNo``, a ``NewType`` over ``int``, to define after a class whose version column is
declared with it (a key-like column is read through ``NewType``s)."""


# --------------------------------------------------------------------------- values and events

_EXTRA_VALUE = """
@value
class Extra:
{body}
"""


def value_module(*lines: str, after: str = "") -> types.ModuleType:
    """``BASE``'s classes, then ``@value class Extra`` with one body line per ``lines`` item
    (no entity embeds it), then ``after``."""
    source = HEADER + BASE.format(root="") + _EXTRA_VALUE.format(body=indented(lines)) + after
    return build_module(source)


TALLY = """
class Tally(Entity, table="tallies", aggregate_root=True):
    id: Col[int] = pk(generated="identity")
"""
"""An aggregate root with an ``identity`` key."""

_SHIPPED = """
@event(aggregate=lambda: {aggregate})
class Shipped:
{body}
"""


def event_source(aggregate: str, *lines: str, after: str = "") -> str:
    """The source of ``event_module``."""
    shipped = _SHIPPED.format(aggregate=aggregate, body=indented(lines))
    return HEADER + BASE.format(root="") + TALLY + shipped + after


def event_module(aggregate: str, *lines: str, after: str = "") -> types.ModuleType:
    """``BASE``'s classes and ``Tally``, then ``@event(aggregate=lambda: <aggregate>) class
    Shipped`` with one body line per ``lines`` item, then ``after``."""
    return build_module(event_source(aggregate, *lines, after=after))


LOGGED = """


@event(aggregate=lambda: Logged.root_id)
class Logged:
    root_id: Col[Id[Root]]
"""
"""A second, well-formed event, to define after a class whose field names it."""

LATE_ENTITY = """


class Late(Entity, table="lates"):
    id: Col[Id[Late]] = pk()
    y: Col[object]
"""
"""An entity with a field that has no column type, to define after a value or an event."""

LATE_VALUE = """


@value
class Late:
    x: Col[object]
"""
"""A value with a field that has no column type, to define after an event."""

NULLABLE_SHIPPED = """


@event(aggregate=lambda: Shipped.root_id)
class Shipped:
    root_id: Col[Id[Root] | None]
"""
"""An event whose aggregate column is nullable (V1)."""


# --------------------------------------------------------------------------- keys and layouts

_NEWTYPE_KEYS = """
from typing import NewType


class Counter(Entity, table="counters"):
    id: Col[CounterId] = pk(generated="identity")


CounterId = NewType("CounterId", int)


class Tick(Entity, table="ticks"):
    id: Col[Id[Tick]] = pk()
    counter_id: Col[CounterId] = fk(lambda: Counter)
"""


def newtype_key_module() -> types.ModuleType:
    """``Counter``, whose identity key is declared ``Col[CounterId]`` (``CounterId =
    NewType("CounterId", int)``, defined after it), and ``Tick``, whose fk to it is declared
    ``Col[CounterId]`` too."""
    return build_module(HEADER + _NEWTYPE_KEYS)


_SKIPPED_BASE = """
class Base:
    def __init_subclass__(cls, **kwargs):
        pass


class Pointer(Entity, table="pointers"):
    id: Col[Id[Pointer]] = pk()
    odd_id: Col[Id[Odd]] = fk(lambda: Odd)


class Odd(Base, Entity, table="odds"):
    id: Col[Id[Odd]] = pk()
"""


def skipped_base_module() -> types.ModuleType:
    """``Odd`` derives from ``Base, Entity``, and ``Base.__init_subclass__`` does not call
    ``super()``, so ``Odd`` skipped the class-creation checks and has no layout; ``Pointer``,
    collected first, has an fk to it."""
    return build_module(HEADER + _SKIPPED_BASE)


# --------------------------------------------------------------------------- outside the registry

CATALOG = "shop.catalog"
"""The module that defines the classes ``outside_module`` re-exports."""

_CATALOG_SOURCE = """
@value
class Money:
    amount: Col[Decimal]


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


class Root(Entity, table="roots", aggregate_root=True):
    id: Col[Id[Root]] = pk()
    things: Owned[list[Thing]] = owns_many(lambda: Thing.root_id)


class Note(Entity, table="notes"):
    id: Col[Id[Note]] = pk()
    thing_id: Col[Id[Thing]] = fk(lambda: Thing)
"""

_INSIDE = """
class Home(Entity, table="homes", aggregate_root=True):
    id: Col[Id[Home]] = pk()
    version: Col[int] = version_column()


class Thing(Entity, table="things"):
    id: Col[Id[Thing]] = pk()
{body}
"""


PAIR = """


@value
class Pair:
    user_id: Col[Id[User]]
"""
"""A value whose field holds the key of ``User`` (of the catalog, in ``outside_module``)."""


def catalog_module() -> types.ModuleType:
    """``shop.catalog``: ``Money``, ``User``, ``Root`` (owning ``Thing`` of the module it is
    bound in) and ``Note`` (an fk to that ``Thing``)."""
    return build_module(HEADER + _CATALOG_SOURCE, name=CATALOG)


def outside_source(*lines: str, after: str = "") -> str:
    """The source of ``outside_module``."""
    return HEADER + _INSIDE.format(body=indented(lines)) + after


def outside_module(catalog: types.ModuleType, *lines: str, after: str = "") -> types.ModuleType:
    """``shop.models``: ``Home`` (an aggregate root) and ``Thing`` with one body line per
    ``lines`` item, then ``after``; ``Money``, ``User``, ``Root`` and ``Note`` of ``catalog``
    are bound in it (re-exported, so ``collect`` of this module alone leaves them out). The
    catalog's lambdas name ``Thing``, so ``Thing`` is bound in the catalog too."""
    names = ("Money", "User", "Root", "Note")
    namespace = {name: catalog.__dict__[name] for name in names}
    module = build_module(outside_source(*lines, after=after), namespace=namespace)
    catalog.__dict__["Thing"] = module.__dict__["Thing"]
    return module


NESTED = """
class Outer:
    class User(Entity, table="nested_users"):
        id: Col[Id[Outer.User]] = pk()


def make_user():
    class User(Entity, table="local_users"):
        id: Col[Id[User]] = pk()

    return User


LocalUser = make_user()


class Thing(Entity, table="things"):
    id: Col[Id[Thing]] = pk()
{body}
"""
"""A class nested in another (``Outer.User``) and one built in a function, bound at module
level (``LocalUser``, qualified name ``make_user.<locals>.User``), then ``Thing``."""


def nested_module(*lines: str) -> types.ModuleType:
    return build_module(HEADER + NESTED.format(body=indented(lines)))


# --------------------------------------------------------------------------- the registry

KINDS = """
class Status(StrEnum):
    OPEN = "open"


class Helper:
    pass


@value
class Money:
    amount: Col[Decimal]


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


@event(aggregate=lambda: Paid.order_id)
class Paid:
    order_id: Col[Id[Order]]


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()


@value
class Price:
    amount: Col[Decimal]


Alias = User
constant = 7
function = lambda: User
"""
"""Every kind in an interleaved order, a plain class, an enum, a second name for ``User`` and
values that are not classes."""


def kinds_module(name: str = MODULE) -> types.ModuleType:
    return build_module(HEADER + KINDS, name=name)


def registry_of_names(
    module: types.ModuleType,
    *,
    entities: Iterable[str] = (),
    values: Iterable[str] = (),
    events: Iterable[str] = (),
) -> Registry:
    """``Registry(...)`` built directly (not through ``Registry.of``) from the classes ``module``
    binds under each slot's names, in order."""
    return Registry(
        entities=tuple(module.__dict__[name] for name in entities),
        values=tuple(module.__dict__[name] for name in values),
        events=tuple(module.__dict__[name] for name in events),
    )


_IMPORTER = """
class Shop(Entity, table="shops"):
    id: Col[Id[Shop]] = pk()
"""


def importer_module(source: types.ModuleType, name: str) -> types.ModuleType:
    """A module ``name`` defining ``Shop``, with ``User`` of ``source`` bound in it before."""
    return build_module(HEADER + _IMPORTER, name=name, namespace={"User": source.__dict__["User"]})


# --------------------------------------------------------------------------- design 4.2

SHOP = """
class OrderStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"


class PaymentMethod(StrEnum):
    CARD = "card"
    BANK = "bank"


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()
    name: Col[str]


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk(generated="uuid7")
    number: Col[str] = column(unique=True, length=20)
    status: Col[OrderStatus] = column(default=OrderStatus.PENDING, enum_as="text")
    paid_with: Col[PaymentMethod | None] = column(default=None)
    paid_at: Col[datetime | None] = column(default=None)
    total: Col[Money] = embedded(prefix="total_")
    user_id: Col[Id[User]] = fk(lambda: User)
    user: Rel[User] = many_to_one(via=lambda: Order.user_id)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id, order_by=lambda: Item.position)
    version: Col[int] = version_column()
    created_at: Col[datetime] = column(server_default=server_now())


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk(generated="uuid7")
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    sku: Col[str] = column(length=40)
    price: Col[Money] = embedded(prefix="price_")
    position: Col[int] = column()


@event(aggregate=lambda: OrderPaid.order_id)
class OrderPaid:
    order_id: Col[Id[Order]]
    user_id: Col[Id[User]]
    total: Col[Money]
    paid_at: Col[datetime]
"""
"""Design section 4.2's example without ``Meta`` and ``@invariant`` (E3)."""


def shop_module() -> types.ModuleType:
    return build_module(HEADER + SHOP, name="shop.billing.entities")


# --------------------------------------------------------------------------- ownership (O1-O8)

_OWNED_ITEM = """
class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
"""

OWNERSHIP: Mapping[str, str] = types.MappingProxyType(
    {
        "owns-many-over-a-plain-fk": """
class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    payments: Owned[list[Payment]] = owns_many(lambda: Payment.order_id)


class Payment(Entity, table="payments"):
    id: Col[Id[Payment]] = pk()
    order_id: Col[Id[Order]] = fk(lambda: Order)
""",
        "parent-fk-no-owns-many-names": """
class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
"""
        + _OWNED_ITEM,
        "parent-fk-two-owns-many-name": """
class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)
    more_items: Owned[list[Item]] = owns_many(lambda: Item.order_id)
"""
        + _OWNED_ITEM,
        "parent-fk-of-another-class": """
class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)


class Cart(Entity, table="carts", aggregate_root=True):
    id: Col[Id[Cart]] = pk()
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)
"""
        + _OWNED_ITEM,
        "owns-many-on-a-class-that-is-not-a-root": """
class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)
"""
        + _OWNED_ITEM,
        "child-is-an-aggregate-root": """
class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)


class Item(Entity, table="items", aggregate_root=True):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
""",
        "child-declares-owns-many": """
class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    parts: Owned[list[Part]] = owns_many(lambda: Part.item_id)


class Part(Entity, table="parts"):
    id: Col[Id[Part]] = pk()
    item_id: Col[Id[Item]] = parent_fk(lambda: Item)
""",
        "child-has-a-second-parent-fk": """
class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)


class Cart(Entity, table="carts", aggregate_root=True):
    id: Col[Id[Cart]] = pk()
    items: Owned[list[Item]] = owns_many(lambda: Item.cart_id)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    cart_id: Col[Id[Cart]] = parent_fk(lambda: Cart)
""",
        "identity-key-root-owns-many": """
class Tally(Entity, table="tallies", aggregate_root=True):
    id: Col[int] = pk(generated="identity")
    ticks: Owned[list[Tick]] = owns_many(lambda: Tick.tally_id)


class Tick(Entity, table="ticks"):
    id: Col[Id[Tick]] = pk()
    tally_id: Col[int] = parent_fk(lambda: Tally)
""",
        "many-to-one-over-a-parent-fk": """
class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    order: Rel[Order] = many_to_one(via=lambda: Item.order_id)
""",
    }
)
"""One source per ownership case of ADR-0010 (proposals 2 and 5), by name; the last is
allowed."""


def ownership_module(case: str) -> types.ModuleType:
    return build_module(HEADER + OWNERSHIP[case])
