"""Misuse of comparisons is a type error under pyright and mypy (#9 part D, design 8.2 and 11.8).

The codes are the ones the #9 part D probes observed on variant V-D6 (``is_null()`` by a self
type, ``None`` overloads on ``==`` / ``!=`` only, ``in_(value, *values)``, ``Pred``'s constructor
typed ``Never``, ``__hash__: None = None``). A rejected comparison stands in an ``assert``
statement, where both checkers report the operator code alone (spike 0006). ``==`` with a value of
the wrong type falls back to ``bool`` in both checkers, so it is rejected where a predicate is
required (``Order.where``). ``{Order.amount}`` is not pinned: pyright reports
``reportUnhashable``, mypy accepts it (a residual gap, design 8.2). With ``v: Decimal | int``,
``Order.where(Order.amount == v)`` is rejected by both, but the bare ``Order.amount == v`` is typed
differently (pyright ``Pred[Order] | bool``, mypy ``bool``) and is not pinned. ``UseIsNull`` is a
type only: its one constructor parameter is ``Never``, like ``Pred``'s.
"""

# ruff: noqa: E711

from collections.abc import Hashable
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from platina import Col, Entity, Id, column, embedded, fk, pk, server_now, value
from platina.core.expr.nodes import Node
from platina.core.expr.pred import Pred, UseIsNull


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk(generated="uuid7")
    number: Col[str] = column(unique=True, length=20)
    total: Col[Money] = embedded(prefix="total_")
    user_id: Col[Id[User] | None] = fk(lambda: User)
    amount: Col[Decimal] = column()
    active: Col[bool] = column()
    paid_at: Col[datetime | None] = column()
    created_at: Col[datetime] = column(server_default=server_now())


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    amount: Col[Decimal] = column()
    count: Col[int] = column()


def takes_hashable(h: Hashable) -> None: ...


def comparisons(q: Pred[object]) -> None:
    # fmt: off
    Order.number.is_null()  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: is_null() exists on a nullable column only
    Order.number.is_not_null()  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: is_not_null() exists on a nullable column only
    Order.where(Order.paid_at == None)  # expect-error[reportArgumentType, arg-type]: == None is UseIsNull, not a predicate; is_null()
    Order.where(Order.paid_at != None)  # expect-error[reportArgumentType, arg-type]: != None is UseIsNull, not a predicate; is_not_null()
    assert Order.created_at >= None  # expect-error[reportOperatorIssue, operator]: a non-null column ordered against None
    assert Order.total.path(Money.amount) >= 0  # expect-error[reportOperatorIssue, operator]: no widening from int to Decimal
    Order.where(Order.number == 1)  # expect-error[reportArgumentType, arg-type]: an int is not a str; == falls back to bool
    assert Order.amount == Wallet.count  # expect-error[reportOperatorIssue, operator]: a Decimal column against an int column
    assert Order.id == Wallet.id  # expect-error[reportOperatorIssue, operator]: keys of different entities
    Order.where(Wallet.count == 1)  # expect-error[reportArgumentType, arg-type]: a predicate over another entity
    Order.where(Order.amount == Wallet.amount)  # expect-error[reportArgumentType, arg-type]: Pred[Order | Wallet] mentions another entity
    Order.where(Money.amount >= Decimal(1))  # expect-error[reportArgumentType, arg-type]: a predicate over a value class
    narrowed: Pred[Order] = q  # expect-error[reportAssignmentType, assignment]: Pred is covariant, not contravariant
    # fmt: on
    del narrowed


def wider_values(v: Decimal | int) -> None:
    # fmt: off
    Order.where(Order.amount == v)  # expect-error[reportArgumentType, arg-type]: a Decimal | int is not a Decimal
    # fmt: on


def membership(uuids: list[UUID]) -> None:
    # fmt: off
    Order.number.in_(["A", "B"])  # expect-error[reportArgumentType, arg-type]: a list is starred, in_(*values)
    Order.number.in_()  # expect-error[reportCallIssue, call-arg]: in_ needs at least one value
    Order.number.in_("A", 1)  # expect-error[reportArgumentType, arg-type]: an int is not a str
    Order.id.in_(*uuids)  # expect-error[reportArgumentType, arg-type]: a UUID is not an Id[Order]
    # fmt: on


def predicates(node: Node) -> None:
    # fmt: off
    Pred()  # expect-error[reportCallIssue, call-arg]: Pred has no public constructor
    Pred(node)  # expect-error[reportArgumentType, arg-type]: the one parameter is Never, so no argument fits
    UseIsNull(None)  # expect-error[reportArgumentType, arg-type]: UseIsNull is a type only; its one parameter is Never
    # fmt: on


def hashing_and_truth() -> None:
    # fmt: off
    takes_hashable(Order.amount)  # expect-error[reportArgumentType, arg-type]: a column is unhashable (__hash__: None)
    Order.where(Order.active is True)  # expect-error[reportArgumentType, arg-type, comparison-overlap]: `is` gives a bool, not a predicate; == True
    # fmt: on
