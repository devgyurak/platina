"""Declarations and builders for the tests of #9 part E3: ``Check``, ``Index``, ``@invariant``,
``Column.desc()`` and an entity's ``Meta``.

Like ``tests/support/seal.py`` (whose ``build_module`` and ``BASE`` this reuses), every
declaration a test creates or seals is source text executed in a module of its own, so each test
gets its own classes and the suite can run each test on 8 threads at once. The sources start with
``HEADER`` plus ``from functools import cached_property`` and ``from platina import Check, Index,
invariant``: until E3 exists that import fails
inside the test that builds the module, never at collection, so this module's own imports are
names that exist since E2.

Builders:
- ``thing_source`` / ``thing_module``: ``BASE``'s classes (``Root`` owns ``Thing``), then
  ``before``, then ``Thing``
  with a key, a parent key, the version column, ``a`` / ``b`` (``int``), ``name`` (``str``),
  ``maybe`` (``int | None``) and the embedded ``total`` (``Money``), with one more body block per
  argument, then ``Wallet`` (an entity with ``a``, ``maybe`` and ``total`` of its own), then
  ``after``. ``meta`` / ``indexes`` / ``checks`` / ``invariant_method`` write the body blocks;
  ``META_BASE`` is a ``before`` defining ``TableOptions``, a class holding ``indexes``, and
  ``DERIVED_META`` a block ``class Meta(TableOptions):``;
  ``USER_RELATION`` is a block adding the relation ``Thing.user`` and ``TRAP`` an ``after``
  defining ``Trap``, whose ``__platina_ref__`` access raises.
- ``record_module``: a ``@value`` or ``@event`` class with extra body blocks.
- ``wide_module``: an entity with 33 ``int`` columns and one index over the first ``count``.
- ``design_shop_source`` / ``design_shop_module``: design section 4.2's example as written there,
  ``Meta`` and ``@invariant`` included.
- ``descriptor``: a ``staticmethod`` / ``classmethod`` / ``property`` / ``cached_property``
  object to decorate.
- ``fresh_function`` / ``fresh_callable``: a new function object per call (``@invariant`` marks
  the function it decorates, so a shared one would be marked by the first of the 8 threads), and
  the callables ``@invariant`` refuses: a builtin, a ``partial``, a coroutine, generator and
  async generator function.

This module must not use ``from __future__ import annotations``: the declarations reject string
annotations.
"""

import functools
import textwrap
import types
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping

from platina import Col, value
from tests.support.seal import BASE, HEADER, MODULE, OWNS_THINGS, SHOP, build_module, indented

CONSTRAINTS_HEADER = (
    HEADER
    + "\nfrom functools import cached_property\nfrom platina import Check, Index, invariant\n"
)
"""``HEADER``, ``cached_property`` and the E3 names."""


@value
class Blob:
    """A value whose field has no column type: ``Blob.data.desc()`` is rejected for its kind."""

    data: Col[bytes]


# --------------------------------------------------------------------------- body blocks


def meta(*lines: str) -> str:
    """``class Meta:`` with one line per ``lines`` item (``pass`` when there is none)."""
    return "class Meta:\n" + _indent("\n".join(lines or ("pass",)))


def indexes(*bodies: str) -> str:
    """``indexes = (Index(lambda: <body>), ...)``, one ``Index`` per line, for ``meta``."""
    return _tuple("indexes", "Index", bodies)


def checks(*bodies: str) -> str:
    """``checks = (Check(lambda: <body>), ...)``, one ``Check`` per line, for ``meta``."""
    return _tuple("checks", "Check", bodies)


_WRAPPED_SIGNATURES: Mapping[str, str] = types.MappingProxyType(
    {
        "": "(self)",
        "staticmethod": "()",
        "classmethod": "(cls)",
        "property": "(self)",
        "cached_property": "(self)",
    }
)


def invariant_method(name: str, fields: str, *, wrapper: str = "") -> str:
    """``@invariant(fields=lambda: <fields>)`` on ``def <name>(self) -> bool``; ``wrapper``
    (``"staticmethod"``, ``"classmethod"``, ``"property"`` or ``"cached_property"``) is applied
    above it."""
    lines = [
        f"@invariant(fields=lambda: {fields})",
        f"def {name}{_WRAPPED_SIGNATURES[wrapper]} -> bool:",
        "    return True",
    ]
    if wrapper:
        lines.insert(0, f"@{wrapper}")
    return "\n".join(lines)


def _tuple(attribute: str, wrapper: str, bodies: Iterable[str]) -> str:
    items = "".join(f"\n    {wrapper}(lambda: {body})," for body in bodies)
    return f"{attribute} = ({items}\n)"


def _indent(block: str) -> str:
    return textwrap.indent(block, "    ")


# --------------------------------------------------------------------------- Thing and Wallet

_THING = """
class Thing(Entity, table="things"):
    id: Col[Id[Thing]] = pk()
    root_id: Col[Id[Root]] = parent_fk(lambda: Root)
    a: Col[int]
    b: Col[int]
    name: Col[str]
    maybe: Col[int | None] = column(default=None)
    total: Col[Money] = embedded(prefix="total_")
    v: Col[int] = version_column()
{body}


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    a: Col[int]
    maybe: Col[int | None] = column(default=None)
    total: Col[Money] = embedded(prefix="total_")
"""


USER_RELATION = """user_id: Col[Id[User]] = fk(lambda: User)
user: Rel[User] = many_to_one(via=lambda: Thing.user_id)"""
"""A body block for ``thing_module``: ``Thing.user``, a ``many_to_one`` relation (a
``RelColumn``, not a column) to ``User`` through ``Thing.user_id``."""

META_BASE = """

class TableOptions:
    indexes = (Index(lambda: (Thing.a,)),)
"""
"""``before`` for ``thing_module``: ``TableOptions``, a class holding ``indexes``, for
``DERIVED_META`` to derive from."""

DERIVED_META = "class Meta(TableOptions):\n    pass"
"""A body block for ``thing_module``: a ``Meta`` deriving from ``META_BASE``'s ``TableOptions``."""

TRAP = """

class Trap:
    @property
    def __platina_ref__(self):
        raise RuntimeError("trap")
"""
"""``after`` for ``thing_module``: ``Trap()`` is an object whose ``__platina_ref__`` access
raises ``RuntimeError``."""


def thing_source(*blocks: str, root: Iterable[str] = (), before: str = "", after: str = "") -> str:
    """The source of ``thing_module``."""
    body = _indent("\n\n".join(blocks)) if blocks else ""
    root_lines = indented((OWNS_THINGS, *root))
    return (
        CONSTRAINTS_HEADER
        + BASE.format(root=root_lines)
        + before
        + _THING.format(body=body)
        + after
    )


def thing_module(
    *blocks: str,
    root: Iterable[str] = (),
    before: str = "",
    after: str = "",
    name: str = MODULE,
    file: str = "<string>",
) -> types.ModuleType:
    """``Thing`` with one more body block per ``blocks`` item (a field line, ``meta(...)``,
    ``invariant_method(...)``); ``root`` adds lines to ``Root``, ``before`` precedes ``Thing`` and
    ``after`` follows ``Wallet``."""
    source = thing_source(*blocks, root=root, before=before, after=after)
    return build_module(source, name=name, file=file)


# --------------------------------------------------------------------------- values and events

_RECORDS: Mapping[str, str] = types.MappingProxyType(
    {
        "value": """
@value
class Extra:
    amount: Col[Decimal]
{body}
""",
        "event": """
@event(aggregate=lambda: Extra.root_id)
class Extra:
    root_id: Col[Id[Root]]
{body}
""",
    }
)


def record_module(kind: str, *blocks: str) -> types.ModuleType:
    """``BASE``'s classes, then a ``@value`` (``kind="value"``) or ``@event`` (``"event"``) class
    ``Extra`` with one more body block per ``blocks`` item."""
    body = _indent("\n\n".join(blocks))
    return build_module(
        CONSTRAINTS_HEADER + BASE.format(root="") + _RECORDS[kind].format(body=body)
    )


# --------------------------------------------------------------------------- wide indexes

WIDE_COLUMNS = 33
"""One more than PostgreSQL 18.6's 32 columns per index."""


def wide_module(count: int) -> types.ModuleType:
    """``class Wide(Entity)`` with ``int`` columns ``c0`` ... ``c32`` and one index over
    ``Wide.c0`` ... ``Wide.c<count - 1>``."""
    columns = "\n".join(f"    c{n}: Col[int]" for n in range(WIDE_COLUMNS))
    indexed = ", ".join(f"Wide.c{n}" for n in range(count))
    source = f"""
class Wide(Entity, table="wides"):
    id: Col[Id[Wide]] = pk()
{columns}

    class Meta:
        indexes = (Index(lambda: ({indexed},)),)
"""
    return build_module(CONSTRAINTS_HEADER + source)


# --------------------------------------------------------------------------- design 4.2

_ORDER_TAIL = "    created_at: Col[datetime] = column(server_default=server_now())\n"

_ORDER_CONSTRAINTS = """
    class Meta:
        indexes = (Index(lambda: (Order.user_id, Order.created_at.desc())),)
        checks = (Check(lambda: Order.total.path(Money.amount) >= Decimal(0)),)

    @invariant(fields=lambda: (Order.status, Order.total))
    def paid_requires_total(self) -> bool:
        return self.status is not OrderStatus.PAID or self.total.amount > 0
"""


def design_shop_source() -> str:
    """Design section 4.2's example, ``Meta`` and ``@invariant`` included."""
    return CONSTRAINTS_HEADER + SHOP.replace(_ORDER_TAIL, _ORDER_TAIL + _ORDER_CONSTRAINTS)


def design_shop_module() -> types.ModuleType:
    return build_module(design_shop_source(), name="shop.billing.entities")


# --------------------------------------------------------------------------- descriptors


def _rule(*args: object) -> bool:
    return True


_DESCRIPTORS: Mapping[str, Callable[[], object]] = types.MappingProxyType(
    {
        "staticmethod": lambda: staticmethod(_rule),
        "classmethod": lambda: classmethod(_rule),
        "property": lambda: property(_rule),
        "cached_property": lambda: functools.cached_property(_rule),
    }
)


def descriptor(kind: str) -> object:
    """A fresh ``staticmethod``, ``classmethod``, ``property`` or ``cached_property`` object
    wrapping a function."""
    return _DESCRIPTORS[kind]()


def fresh_function() -> Callable[[int], bool]:
    """A new function object, outside any class, for ``@invariant`` to mark."""

    def is_even(number: int) -> bool:
        return number % 2 == 0

    return is_even


def _coroutine_function() -> object:
    async def rule(self: object) -> bool:
        return True

    return rule


def _generator_function() -> object:
    def rule(self: object) -> Iterator[bool]:
        yield True

    return rule


def _async_generator_function() -> object:
    async def rule(self: object) -> AsyncIterator[bool]:
        yield True

    return rule


_CALLABLES: Mapping[str, Callable[[], object]] = types.MappingProxyType(
    {
        "builtin": lambda: len,
        "partial": lambda: functools.partial(fresh_function()),
        "coroutine-function": _coroutine_function,
        "generator-function": _generator_function,
        "async-generator-function": _async_generator_function,
    }
)


def fresh_callable(kind: str) -> object:
    """A callable ``@invariant`` refuses, new per call but the builtin ``len``: ``"builtin"``,
    ``"partial"``, ``"coroutine-function"``, ``"generator-function"`` or
    ``"async-generator-function"``."""
    return _CALLABLES[kind]()


def mentions(text: str, *names: str) -> bool:
    """Whether ``text`` contains every one of ``names``."""
    return all(name in text for name in names)
