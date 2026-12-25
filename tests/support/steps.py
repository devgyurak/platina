"""Steps for the tests of ``@step`` (#13)."""

from collections.abc import AsyncGenerator, Generator
from typing import Any, Final, cast

from platina import Changes, chain, step
from tests.support.changes import Cart, Line


@step
def add_line(cart: Cart, count: int, ids: list[object] | None = None) -> Changes:
    """Add a line."""
    line = Line(count=count)
    if ids is not None:
        ids.append(line.id)
    return cart.set(Cart.lines.add(line))


@step
def returns(value: object) -> Changes:
    return cast(Changes, value)


@step
def forgets_line(cart: Cart) -> Changes:
    Line(count=1)
    return cart.set(Cart.count.to(1))


@step
def nested_forgets_line(cart: Cart) -> Changes:
    with chain(cart) as (c, view):
        c.run(forgets_line, view)
    return c.changes


def _built_line() -> Line:
    return Line(count=1)


@step
def builds_in_a_helper(cart: Cart) -> Changes:
    return cart.set(Cart.lines.add(_built_line()))


@step
def call_with_moved_cart(cart: Cart) -> Changes:
    with chain(cart) as (c, _):
        return c.changes


async def coroutine() -> Changes:
    return Changes()


async def async_generator() -> AsyncGenerator[Changes]:
    yield Changes()


def generator() -> Generator[Changes]:
    yield Changes()


SUSPENDING: Final[tuple[Any, ...]] = (coroutine, async_generator, generator)
NOT_FUNCTIONS: Final[tuple[Any, ...]] = (1, len, Cart, add_line)
