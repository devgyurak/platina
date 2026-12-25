"""Use cases for the tests of ``@usecase``, ``bind`` and their seal checks (#94, #12)."""

import types
from collections.abc import AsyncGenerator, Callable, Generator, Mapping
from datetime import UTC, datetime
from typing import Any, Final, cast
from uuid import UUID

from platina import INJECTED, Changes, Now, chain, insert, usecase
from platina.core.model.registry import Registry, collect
from platina.core.model.seal import seal_entities
from platina.core.model.seal_usecases import seal_usecases
from platina.core.model.usecases import Usecase
from platina.core.plan.usecases import UsecaseRecord
from platina.core.snapshot.ids import IdSource, installed
from tests.support.changes import Cart, Line, cart_with
from tests.support.ids import source_of
from tests.support.seal import build_module

NOW: Final = datetime(2026, 12, 24, 9, 30, tzinfo=UTC)
NAME: Final = "tests.support.usecases"
LOADED: Final = cart_with()


@usecase
def fill(cart: Cart, count: int = 2, *, note: str | None = None, now: Now = INJECTED) -> Changes:
    """Fill a cart."""
    return cart.set(Cart.count.to(count), Cart.note.to(note or now.isoformat()))


@usecase
def add_line(cart: Cart, ids: list[object]) -> Changes:
    line = Line(count=1)
    ids.append(line.id)
    return cart.set(Cart.lines.add(line))


@usecase
def add_two_lines(cart: Cart, ids: list[object]) -> Changes:
    with chain(cart) as (c, view):
        c.run(add_line, view, ids)
        c.run(add_line, view, ids)
    return c.changes


@usecase
def new_cart(ids: list[object], price: Any) -> Changes:
    cart = Cart(count=1, price=price)
    ids.append(cart.id)
    return insert(cart)


@usecase
def returns(value: object) -> Changes:
    return cast(Changes, value)


@usecase
def forgets_line(cart: Cart) -> Changes:
    Line(count=1)
    return cart.set(Cart.count.to(1))


@usecase
def raises(error: Exception) -> Changes:
    raise error


def untyped(value: object) -> Any:
    """``value`` for a call the checkers refuse."""
    return value


def add_line_with_ids_of(key: UUID, cart: Cart) -> list[object]:
    """The key of the line a direct call creates while another source is installed."""
    ids: list[object] = []
    with installed(source_of(key)):
        add_line(cart, ids)
    return ids


def add_two_lines_with(source: IdSource, cart: Cart) -> list[object]:
    """The keys of the lines two nested calls create while ``source`` is installed."""
    ids: list[object] = []
    with installed(source):
        add_two_lines(cart, ids)
    return ids


@usecase
def edit_all(carts: object, more: object = None) -> Changes:
    return Changes()


@usecase
def edit_default(cart: Cart = LOADED) -> Changes:
    return Changes()


@usecase
def takes_self(self: int) -> Changes:
    return Changes()


def nested_function() -> Callable[..., Changes]:
    def inner() -> Changes:
        return Changes()

    return inner


class Service:
    """A function of a class takes ``self``, which no run has."""

    def method(self, cart: Cart) -> Changes:
        return Changes()

    @staticmethod
    def static(cart: Cart) -> Changes:
        return Changes()


async def coroutine() -> Changes:
    return Changes()


async def async_generator() -> AsyncGenerator[Changes]:
    yield Changes()


def generator() -> Generator[Changes]:
    yield Changes()


def takes_args(*carts: Cart) -> Changes:
    return Changes()


def takes_kwargs(**carts: Cart) -> Changes:
    return Changes()


SUSPENDING: Final[tuple[Any, ...]] = (coroutine, async_generator, generator)
NOT_FUNCTIONS: Final[tuple[Any, ...]] = (1, len, Cart, fill)
VARIADIC: Final[tuple[Any, ...]] = (takes_args, takes_kwargs)

# --------------------------------------------------------------------------- seal

USECASES: Final = "shop.usecases"

_HEADER = """
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal

from platina import (
    INJECTED, REPEATABLE_READ, Changes, Col, Entity, Id, Now, Retry, event, pk, usecase, value,
    version_column,
)


@value
class Money:
    amount: Col[int]


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    version: Col[int] = version_column()


@event(aggregate=lambda: Paid.order_id)
class Paid:
    order_id: Col[Id[Order]]


type Clock = Now
type Orders = Annotated[Order | None, "x"]
type Tree = list[Tree] | Id[Order] | None
type Pair[T] = tuple[T, Id[Order]]
type Quoted[T] = list["Order"]


class Box[T]:
    pass

"""


ACT_LINE: Final = _HEADER.count("\n") + 2
"""The line of ``act``'s decorator in ``usecase_module``."""


def usecase_module(
    parameters: str, *, options: str = "", after: str = "", name: str = USECASES
) -> types.ModuleType:
    """``@usecase<options> def act(<parameters>)`` after declarations it can name."""
    return build_module(
        f"{_HEADER}\n@usecase{options}\ndef act({parameters}) -> Changes:\n"
        f"    return Changes()\n\n{after}",
        name=name,
        file=f"/srv/{name.replace('.', '/')}.py",
    )


def importing_module(source: types.ModuleType, parameters: str) -> types.ModuleType:
    """A module ``shop.other`` whose use case ``act`` names classes that ``source`` defines."""
    names = ("Callable", "Changes", "Id", "Money", "Order", "Paid", "Pair", "Tree", "usecase")
    return build_module(
        f"@usecase\ndef act({parameters}) -> Changes:\n    return Changes()\n",
        name="shop.other",
        namespace={name: source.__dict__[name] for name in names},
    )


def seal_module(*modules: types.ModuleType) -> dict[str, UsecaseRecord]:
    registry = collect(modules)
    return dict(seal_usecases(registry, seal_entities(registry)))


def seal_declarations(*declarations: type | Usecase[...]) -> Mapping[str, UsecaseRecord]:
    registry = Registry.of(*declarations)
    return seal_usecases(registry, seal_entities(registry))


def filled_with(record: UsecaseRecord) -> list[tuple[str, str | None]]:
    """Each parameter and what the runner fills it with."""
    return [(parameter.name, parameter.injected) for parameter in record.parameters]
