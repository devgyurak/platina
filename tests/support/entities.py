"""Declarations and builders for the entity tests of #9 part B2 (``Entity``, the ID source).

The well-formed entity classes live at module level so every test shares them read-only. An
entity *instance* is built only inside ``installed(...)``, by a ``new_*`` builder here, never at
module level or in a fixture: building one needs an active ID source (ADR-0002 Decision 4), the
source is a ``ContextVar``, and whether a worker thread inherits it may differ on 3.14t.

The ``declare_*`` functions each build one malformed class: a class statement inside
``pytest.raises`` is a compound statement (ruff PT012), and test modules hold no logic. What a
type checker or ruff would flag in this module (a reserved field name, a plain default) is
declared as source text in a ``FreshModule``.

This module must not use ``from __future__ import annotations``: ``Entity`` rejects string
annotations (``tests/support/string_annotations.py`` is the module that has that import).
"""

import copy
import re
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from platina import (
    Col,
    Entity,
    Id,
    column,
    embedded,
    fk,
    parent_fk,
    pk,
    server_now,
    version_column,
)
from platina.core.errors import UsageError
from platina.core.expr.pred import Pred
from platina.core.model.entity import Layout
from platina.core.snapshot.ids import IdSource, installed
from tests.support.fields import FreshModule, Money

ORDER_KEY = UUID("01890000-0000-7000-8000-000000000001")
OTHER_ORDER_KEY = UUID("01890000-0000-7000-8000-000000000002")
USER_KEY = UUID("01890000-0000-7000-8000-0000000000a1")
OTHER_USER_KEY = UUID("01890000-0000-7000-8000-0000000000a2")


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()
    name: Col[str]


class Order(Entity, table="orders", aggregate_root=True):
    """Design section 4.2's ``Order`` without relations: every kind of column B2 has."""

    id: Col[Id[Order]] = pk(generated="uuid7")
    number: Col[str] = column(unique=True, length=20)
    note: Col[str | None] = column(default=None)
    total: Col[Money] = embedded(prefix="total_")
    user_id: Col[Id[User]] = fk(lambda: User)
    version: Col[int] = version_column()
    created_at: Col[datetime] = column(server_default=server_now())


class Item(Entity, table="items"):
    """An owned child of ``Order``: its parent key is not a constructor parameter."""

    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    sku: Col[str] = column(length=40)
    price: Col[Money] = embedded(prefix="price_")
    position: Col[int] = column()


class Review(Entity, table="reviews"):
    """A plain ``fk`` (required), an ``fk`` with a default (optional) and a bare ``Col``."""

    id: Col[Id[Review]] = pk()
    order_id: Col[Id[Order]] = fk(lambda: Order)
    author_id: Col[Id[User] | None] = fk(lambda: User, default=None)
    text: Col[str]


class Counter(Entity, table="counters"):
    """A database ``identity`` key: a new counter has no key until commit."""

    id: Col[int] = pk(generated="identity")
    name: Col[str]


class Tag(Entity, table="tags"):
    id: Col[Id[Tag]] = pk()
    label: Col[str]


class Label(Entity, table="labels"):
    """The same columns as ``Tag`` in another entity: equality is per entity type."""

    id: Col[Id[Label]] = pk()
    label: Col[str]


class Slug(Entity, table="slugs"):
    """The key declared after another column: storage finds it by its position."""

    label: Col[str]
    id: Col[Id[Slug]] = pk()


# --------------------------------------------------------------------------- ID sources


def constant_source(key: UUID) -> IdSource:
    """An ID source that returns ``key`` on every draw, so two builds can be equal."""
    return lambda: key


def sequence_source(*keys: UUID) -> IdSource:
    """An ID source that returns ``keys`` in order, one per draw."""
    return iter(keys).__next__


def build[T](make: Callable[[], T], source: IdSource) -> T:
    """``make()`` with ``source`` installed: how a use case builds an entity."""
    with installed(source):
        return make()


def build_two[T](make: Callable[[], T], source: IdSource) -> tuple[T, T]:
    """Two ``make()`` calls under one installed ``source``."""
    with installed(source):
        return make(), make()


# --------------------------------------------------------------------------- builders


def new_order(
    *,
    key: UUID = ORDER_KEY,
    number: str = "A-1",
    note: str | None = None,
    amount: Decimal = Decimal(1),
    user_id: UUID = USER_KEY,
) -> Order:
    """A new ``Order`` whose key is ``key``; ``user_id`` is a plain UUID, as a source gives."""
    return build(
        lambda: Order(
            number=number,
            note=note,
            total=Money(amount=amount),
            user_id=cast(Id[User], user_id),
        ),
        constant_source(key),
    )


def new_item(*, key: UUID = ORDER_KEY) -> Item:
    return build(
        lambda: Item(sku="SKU-1", price=Money(amount=Decimal(1)), position=1),
        constant_source(key),
    )


def new_counter(*, name: str = "hits") -> Counter:
    """A new ``Counter``; the source is installed but its key comes from the database."""
    return build(lambda: Counter(name=name), constant_source(ORDER_KEY))


def new_tag(*, key: UUID = ORDER_KEY, label: str = "a") -> Tag:
    return build(lambda: Tag(label=label), constant_source(key))


def new_label(*, key: UUID = ORDER_KEY, label: str = "a") -> Label:
    return build(lambda: Label(label=label), constant_source(key))


def new_slug(*, key: UUID = ORDER_KEY, label: str = "a") -> Slug:
    return build(lambda: Slug(label=label), constant_source(key))


def plain_order() -> Order:
    """``Order(...)`` as user code writes it, under whatever ID source the caller installed
    (none: as at module level or in a plain helper)."""
    return Order(number="A-1", total=Money(amount=Decimal(1)), user_id=cast(Id[User], USER_KEY))


def plain_counter() -> Counter:
    return Counter(name="hits")


def build_inside_source(make: Callable[[], object]) -> object:
    """``make()`` with a constant source installed, for a call expected to raise anyway."""
    return build(make, constant_source(ORDER_KEY))


def call_inside_source(cls: type[object], *args: object, **kwargs: object) -> object:
    """``cls(*args, **kwargs)`` with a source installed: a constructor call that may be wrong."""
    return build(lambda: cast(Any, cls)(*args, **kwargs), constant_source(ORDER_KEY))


def order_arguments(**extra: object) -> dict[str, object]:
    """Valid ``Order(...)`` keyword arguments plus ``extra``."""
    return {"number": "A-1", "total": Money(amount=Decimal(1)), "user_id": USER_KEY, **extra}


def call_order(*args: object, **extra: object) -> object:
    """``Order(*args, number=..., total=..., user_id=..., **extra)`` with a source installed."""
    return call_inside_source(Order, *args, **order_arguments(**extra))


def read_field(instance: object, name: str) -> object:
    """``getattr`` by name, so a parametrized test reads one field per case."""
    return getattr(instance, name)


def raised_usage_error(call: Callable[[], object]) -> UsageError:
    """The ``UsageError`` that ``call()`` raises, for a test whose *given* is a failed call; an
    ``AssertionError`` if it raises none."""
    try:
        call()
    except UsageError as error:
        return error
    raise AssertionError("the call raised no UsageError")


def reinit(order: Order, **changes: object) -> None:
    """``order.__init__(...)`` again, with valid arguments plus ``changes`` and another key's
    source installed, so only the "already built" rule can stop it."""
    build(
        lambda: cast(Any, order).__init__(**order_arguments(**changes)),
        constant_source(OTHER_ORDER_KEY),
    )


def layout_of(cls: type[object]) -> Layout:
    """The layout ``Entity`` recorded for ``cls`` when it was declared."""
    layout: Layout = cls.__dict__["__platina_layout__"]
    return layout


# --------------------------------------------------------------------------- pending methods

_ISSUE = re.compile(r"#\d+")


def _pending_calls(order: Order) -> dict[str, Callable[[], object]]:
    return {
        "ref": lambda: Order.ref(ORDER_KEY),
        "where": lambda: Order.where(cast(Pred[Order], None)),
        "stub": Order.stub,
        "set": order.set,
        "delete": order.delete,
    }


def pending_message(name: str) -> str:
    """The ``NotImplementedError`` text of ``Order.<name>`` (called on a loaded order)."""
    call = _pending_calls(Order.stub())[name]
    try:
        call()
    except NotImplementedError as error:
        return str(error)
    raise AssertionError(f"Order.{name} did not raise NotImplementedError")


def pending_entity_methods() -> dict[str, str]:
    """``{name: "#<issue>"}`` for each of the five ``Entity`` methods that still raises
    ``NotImplementedError`` (ADR-0003, maintainer 2026-11-30)."""
    pending: dict[str, str] = {}
    for name, call in _pending_calls(Order.stub()).items():
        try:
            call()
        except NotImplementedError as error:
            found = _ISSUE.search(str(error))
            pending[name] = "?" if found is None else found.group()
    return pending


# --------------------------------------------------------------------------- malformed entities


def declare_entity_without_pk() -> type[object]:
    class NoKey(Entity, table="no_keys"):
        name: Col[str]

    return NoKey


def declare_entity_with_two_pks() -> type[object]:
    class TwoKeys(Entity, table="two_keys"):
        id: Col[Id[TwoKeys]] = pk()
        other_id: Col[Id[TwoKeys]] = pk()

    return TwoKeys


def declare_entity_with_two_versions() -> type[object]:
    """Two ``version_column()`` fields: both checkers accept it (the gap
    ``tests/typing/pass_entities.py`` pins), class creation rejects the second."""

    class TwoVersions(Entity, table="two_versions"):
        id: Col[Id[TwoVersions]] = pk()
        version: Col[int] = version_column()
        revision: Col[int] = version_column()

    return TwoVersions


def declare_entity_with_unhashable_default(default: object) -> type[object]:
    class WithDefault(Entity, table="with_defaults"):
        id: Col[Id[WithDefault]] = pk()
        items: Col[object] = column(default=default)

    return WithDefault


_PARENT_ENTITY = """

class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
"""


def declare_subclass_of_entity() -> type[object]:
    """``class SpecialOrder(Order, ...)`` with a key of its own, so only the base rule applies
    (source text: a type checker flags the narrowed ``id``)."""
    return declare_entity_class(
        "SpecialOrder", bases='Order, table="special_orders"', prelude=_PARENT_ENTITY
    )


def declare_value_on_entity() -> type[object]:
    """``@value`` applied to an ``Entity`` subclass."""
    return _declare_with_decorator("@value")


def declare_event_on_entity() -> type[object]:
    """``@event(...)`` applied to an ``Entity`` subclass."""
    return _declare_with_decorator("@event(aggregate=lambda: Decorated.id)")


def _declare_with_decorator(decorator: str) -> type[object]:
    source = f"""
from platina import Col, Entity, Id, event, pk, value


{decorator}
class Decorated(Entity, table="decorated"):
    id: Col[Id[Decorated]] = pk()
"""
    return FreshModule(source).get("Decorated")


def call_entity_directly() -> object:
    """``Entity()`` itself, with an ID source installed."""
    return build_inside_source(cast(Any, Entity))


# --------------------------------------------------------------------------- fresh modules

_ENTITY_SOURCE = """
import typing
from datetime import datetime
from decimal import Decimal
from typing import ClassVar, Optional

from platina import (
    Col, Entity, Id, column, embedded, fk, parent_fk, pk, server_now, value, version_column,
)
{prelude}

class {name}({bases}):
{body}
"""

_KEY = "id: Col[Id[{name}]] = pk()"


def declare_entity(
    name: str,
    *body: str,
    bases: str = 'Entity, table="things"',
    prelude: str = "",
    with_key: bool = True,
) -> FreshModule:
    """A fresh module with ``class <name>(<bases>):``, a ``pk()`` key unless ``with_key`` is
    false, and one body line per ``body`` item. ``prelude`` is source placed before the class."""
    lines = [_KEY.format(name=name)] if with_key else []
    lines += list(body) or ["pass"]
    source = _ENTITY_SOURCE.format(
        name=name,
        bases=bases,
        prelude=prelude,
        body="\n".join(f"    {line}" for line in lines),
    )
    return FreshModule(source)


def declare_entity_class(name: str, *body: str, **options: Any) -> type[object]:
    """``declare_entity(...)`` and return the class itself."""
    return declare_entity(name, *body, **options).get(name)


def declare_entity_with_keywords(keywords: str) -> type[object]:
    """``class Keyed(Entity, <keywords>)`` with a key and one column."""
    return declare_entity_class("Keyed", "name: Col[str]", bases=f"Entity, {keywords}")


def declare_entity_with_field(line: str) -> type[object]:
    """``class Fielded(Entity, table="things")`` with a key and the one body ``line``."""
    return declare_entity_class("Fielded", line)


def declare_entity_with_mixin(bases: str) -> type[object]:
    """``class Mixed(<bases>)`` where ``Mixin`` is a plain class and ``Money`` a ``@value``."""
    prelude = """

class Mixin:
    pass


@value
class Money:
    amount: Col[Decimal]
"""
    return declare_entity_class("Mixed", "name: Col[str]", bases=bases, prelude=prelude)


_GENERATED_MEMBERS = {
    "__init__": "def __init__(self) -> None: ...",
    "__eq__": "def __eq__(self, other: object) -> bool: return True",
    "__hash__": "def __hash__(self) -> int: return 0",
    "__setattr__": "def __setattr__(self, name: str, value: object) -> None: ...",
    "__delattr__": "def __delattr__(self, name: str) -> None: ...",
    "__slots__": "__slots__ = ()",
    "__post_init__": "def __post_init__(self) -> None: ...",
    "__init_subclass__": "def __init_subclass__(cls, **kwargs: object) -> None: ...",
    "__copy__": "def __copy__(self) -> object: return self",
    "__deepcopy__": "def __deepcopy__(self, memo: object) -> object: return self",
    "__reduce__": "def __reduce__(self) -> object: return ()",
    "__reduce_ex__": "def __reduce_ex__(self, protocol: object) -> object: return ()",
    "__replace__": "def __replace__(self, **changes: object) -> object: return self",
    "__signature__": "__signature__ = None",
}


def declare_entity_defining(member: str) -> type[object]:
    """``class Defining(Entity, ...)`` whose body also defines ``member``, a method or attribute
    that ``Entity`` owns."""
    return declare_entity_class("Defining", "name: Col[str]", _GENERATED_MEMBERS[member])


_RESERVED_METHODS = {
    "ref": ("@classmethod", "def ref(cls) -> None: ..."),
    "where": ("@classmethod", "def where(cls) -> None: ..."),
    "stub": ("@classmethod", "def stub(cls) -> None: ..."),
    "set": ("def set(self) -> None: ...",),
    "delete": ("def delete(self) -> None: ...",),
}


def declare_entity_with_method(name: str) -> type[object]:
    """``class Defining(Entity, ...)`` with a method named ``name`` (a classmethod for ``ref``,
    ``where`` and ``stub``, as ``Entity`` declares them)."""
    return declare_entity_class("Defining", "name: Col[str]", *_RESERVED_METHODS[name])


_QUIET = """

class Quiet:
    def __init_subclass__(cls, **kwargs: object) -> None:
        pass
"""


def declare_entity_after_a_quiet_base() -> Any:
    """``class Muted(Quiet, Entity, ...)``: ``Quiet.__init_subclass__`` does not call
    ``super()``, so ``Entity``'s declaration checks never run for ``Muted``."""
    return declare_entity_class(
        "Muted", "name: Col[str]", bases='Quiet, Entity, table="things"', prelude=_QUIET
    )


def declare_entity_with_key(line: str) -> type[object]:
    """``class Keyed(Entity, table="things")`` whose key is the body ``line``."""
    return declare_entity_class("Keyed", line, "name: Col[str]", with_key=False)


def new_orphan() -> object:
    """A new ``Orphan`` whose ``parent_fk`` lambda raises ``NameError`` when called."""
    orphan: Any = declare_entity_class(
        "Orphan",
        "order_id: Col[Id[Orphan]] = parent_fk(lambda: Missing)",
        "name: Col[str]",
    )
    return build(lambda: orphan(name="x"), constant_source(ORDER_KEY))


def declare_entity_with_own_repr() -> Any:
    """``class Shown(Entity, ...)`` that defines its own ``__repr__``, which ``Entity`` keeps."""
    return declare_entity_class(
        "Shown", "name: Col[str]", "def __repr__(self) -> str: return 'Shown!'"
    )


def new_shown(shown: Any) -> object:
    """A ``Shown`` built with a source installed."""
    return build(lambda: shown(name="x"), constant_source(ORDER_KEY))


def renumbered(order: Order) -> Order:
    """``copy.replace(order, number=...)``."""
    return copy.replace(order, number="B-2")
