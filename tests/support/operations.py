"""Declarations for the column-operation tests of #9 part C1 (``.to()``, ``.add()``, ``.path()``).

The entities live at module level so every test shares them read-only; the tests reach their
columns by class access only, so no ID source is needed. ``Ledger`` holds one column per value
type ``.add()`` has to tell apart; ``Wallet`` embeds a ``Money`` for increments through a path;
``Tally`` is a child whose parent key is a ``Col[int]``; ``Meter`` spells value types through
``Annotated``, ``type`` aliases and nullable unions; ``Nest`` embeds a value that holds a value;
``Counted`` is an event with a numeric field.

This module must not use ``from __future__ import annotations``: ``Entity`` rejects string
annotations (``tests/support/string_annotations.py`` is the module that has that import).
"""

from collections.abc import Callable
from decimal import Decimal
from enum import Enum, IntEnum, StrEnum
from typing import Annotated, Any, NewType, cast

from platina import Col, Column, Entity, Id, embedded, event, fk, parent_fk, pk, value
from platina.core.expr.pred import Pred
from platina.core.expr.refs import ColumnRef
from tests.support.entities import Counter, Order, User
from tests.support.fields import FreshModule, Money, declare_entity_box


class Status(Enum):
    OPEN = "open"


class Rank(IntEnum):
    LOW = 1


class Code(StrEnum):
    A = "a"


UserNo = NewType("UserNo", int)
"""A ``NewType`` of ``int``: ``.add()`` rejects it, by type and at the call (design 8.2)."""


class Ledger(Entity, table="ledgers"):
    """One column per value type: the numbers ``.add()`` accepts and the types it rejects."""

    id: Col[Id[Ledger]] = pk()
    counter_id: Col[int] = fk(lambda: Counter)
    quantity: Col[int]
    ratio: Col[float]
    price: Col[Decimal]
    label: Col[str]
    paid: Col[bool]
    status: Col[Status]
    rank: Col[Rank]
    code: Col[Code]
    discount: Col[int | None]
    user_ref: Col[Id[User]]
    user_no: Col[UserNo]


class Wallet(Entity, table="wallets"):
    """An entity that embeds a ``Money``: ``Wallet.balance.path(Money.amount).add(...)``."""

    id: Col[Id[Wallet]] = pk()
    balance: Col[Money] = embedded(prefix="balance_")


class Tally(Entity, table="tallies"):
    """An owned child of ``Counter``, an identity-keyed root: its parent key is a ``Col[int]``,
    which the ``.add()`` overloads accept by type (class creation accepts it; seal is later)."""

    id: Col[Id[Tally]] = pk()
    counter_id: Col[int] = parent_fk(lambda: Counter)


# Types as the checkers see them (``Annotated`` stripped, PEP 695 aliases resolved). The
# ``Annotated`` metadata is an int: string metadata is rejected at class creation.
type Amount = Decimal
type MaybeInt = int | None
type MoneyAlias = Money


@event(aggregate=lambda: Counted.counter_id)
class Counted:
    """An event with an ``int`` field: ``Counted.amount.add(1)`` type-checks and builds no op."""

    counter_id: Col[int]
    amount: Col[int]


@value
class Fee:
    """A value with a nullable number: ``Meter.fee.path(Fee.amount).add(...)`` is NULL + n."""

    amount: Col[Decimal | None]


@value
class Outer:
    """A value that holds another value: ``Nest.o.path(Outer.inner)`` is a ``Column`` of a
    ``Money``, whose own ``path`` is rejected as a second step."""

    inner: Col[Money]


class Meter(Entity, table="meters"):
    """Value types spelled through ``Annotated``, ``type`` aliases and nullable unions, for the
    rules of ``.add()`` and ``.path()`` that look through them."""

    id: Col[Id[Meter]] = pk()
    tagged: Col[Annotated[int, 7]]
    amount: Col[Amount]
    maybe_decimal: Col[Decimal | None]
    maybe_float: Col[float | None]
    maybe_int: Col[MaybeInt]
    tagged_maybe: Col[Annotated[int | None, 7]]
    fee: Col[Fee] = embedded(prefix="fee_")
    tagged_money: Col[Annotated[Money, 7]] = embedded(prefix="tagged_")
    money: Col[MoneyAlias] = embedded(prefix="money_")
    maybe_money: Col[Money | None] = embedded(prefix="maybe_")


class Nest(Entity, table="nests"):
    """An entity that embeds a value holding a value (``Outer.inner: Col[Money]``)."""

    id: Col[Id[Nest]] = pk()
    o: Col[Outer] = embedded(prefix="o_")


# Operands that are instances of the marker ``Expr``: a column, a path column and a predicate.
# Built on demand, so a missing ``path`` fails the test that uses it, not the module's import.
_EXPR_OPERANDS: dict[str, Callable[[], object]] = {
    "column": lambda: Order.note,
    "path": lambda: Order.total.path(Money.amount),
    "pred": Pred,
}


def untyped(column: object) -> Any:
    """``column`` with its type erased, for a call the type checkers reject: the test reaches the
    run-time rule that also guards untyped code (a wrong value, a non-numeric ``.add()``)."""
    return cast(Any, column)


def expr_operand(kind: str) -> object:
    """A fresh marker operand of ``kind`` (``"column"``, ``"path"`` or ``"pred"``)."""
    return _EXPR_OPERANDS[kind]()


def column_of_deleted_field() -> tuple[type[object], Column[Any, Any]]:
    """``(Box, Box.inner)`` from a fresh ``class Box(Entity)`` whose ``inner`` field was deleted
    from the class after the column was taken: the column outlives its declaration."""
    box = declare_entity_box("int").get("Box")
    column = box.inner
    delattr(box, "inner")
    return box, column


def ref_chain(first: tuple[type[object], str], *rest: tuple[type[object], str]) -> ColumnRef:
    """``ColumnRef(owner, name, part)`` nested along ``(owner, name)`` steps, outermost first:
    ``ref_chain((Order, "total"), (Money, "amount"))`` is
    ``ColumnRef(Order, "total", ColumnRef(Money, "amount"))``."""
    owner, name = first
    if not rest:
        return ColumnRef(owner, name)
    return ColumnRef(owner, name, ref_chain(*rest))


def rebuilt(ref: ColumnRef) -> ColumnRef:
    """A structurally equal copy of ``ref`` made of new ``ColumnRef`` objects at every level."""
    if ref.part is None:
        return ColumnRef(ref.owner, ref.name)
    return ColumnRef(ref.owner, ref.name, rebuilt(ref.part))


_UNDEFINED_PART_SOURCE = """
from platina import Col, Entity, Id, embedded, pk, value


@value
class Box:
    inner: Col[Later | None]


class Holder(Entity, table="holders"):
    id: Col[Id[Holder]] = pk()
    box: Col[Box] = embedded(prefix="box_")
"""


def declare_holder_of_undefined_part() -> FreshModule:
    """A fresh module with ``@value class Box`` whose ``inner`` is ``Col[Later | None]`` (``Later``
    never defined) and ``class Holder(Entity)`` that embeds it as ``box``."""
    return FreshModule(_UNDEFINED_PART_SOURCE)
