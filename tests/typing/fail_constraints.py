"""Misuse of table constraints, invariants and ``.desc()`` is a type error under pyright and mypy
(#9 part E3, design 4.2 and 11.8, maintainer 2026-12-01).

``Check`` takes a lambda returning a predicate: ``== None`` (``UseIsNull``), ``is True`` (a
``bool``), a bare column and an ordering are not. ``Index`` and ``invariant(fields=...)`` take a
lambda returning a tuple of columns (and, for ``Index``, orderings): a predicate, a relation, a
list and a bare column are not, nor is an ordering in ``fields=``. None of the three takes the
value itself instead of a lambda, and neither ``Index`` nor ``fields=`` takes an empty tuple
(``tuple[X, *tuple[X, ...]]``). ``@invariant`` above ``@property`` decorates no method.
``@invariant`` takes a ``Callable[[Any], bool]``: an ``async def`` method, a generator or async
generator method, a method returning ``None``, a method with a second required parameter and a
``staticmethod`` object (``@invariant`` above ``@staticmethod``) are not one.
``Ordering`` has no public constructor (its one parameter is ``Never``), no ``.desc()`` /
``.asc()``, is no predicate (``where`` rejects it), an ordering of one entity is not one of an
unrelated entity, and it is covariant, not contravariant, in its owner.
"""

# ruff: noqa: E711

from collections.abc import AsyncIterator, Iterator
from datetime import datetime
from enum import StrEnum

from platina import (
    Check,
    Col,
    Entity,
    Id,
    Index,
    Rel,
    column,
    fk,
    invariant,
    many_to_one,
    pk,
    server_now,
)
from platina.core.expr.ordering import Ordering


class OrderStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"


PAID = OrderStatus.PAID


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    status: Col[OrderStatus] = column()
    active: Col[bool] = column()
    paid_at: Col[datetime | None] = column(default=None)
    created_at: Col[datetime] = column(server_default=server_now())
    item_id: Col[Id[Item]] = fk(lambda: Item)
    item: Rel[Item] = many_to_one(via=lambda: Order.item_id)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()


def orderings(ordering: Ordering[Order], wide: Ordering[Order | Item]) -> None:
    # fmt: off
    Ordering(Order.created_at)  # expect-error[reportArgumentType, arg-type]: Ordering has no public constructor; its one parameter is Never
    Order.created_at.desc().desc()  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, attr-defined]: an ordering has no desc()
    Order.created_at.desc().asc()  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, attr-defined]: an ordering has no asc(); ascending is the bare column
    Order.created_at.asc()  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, attr-defined]: a column has no asc(); ascending is the bare column
    Order.where(Order.created_at.desc())  # expect-error[reportArgumentType, arg-type]: an ordering is not a predicate
    narrowed: Ordering[Item] = ordering  # expect-error[reportAssignmentType, assignment]: Order and Item are unrelated owners: an ordering of Order is not one of Item
    contravariant: Ordering[Order] = wide  # expect-error[reportAssignmentType, assignment]: Ordering is not contravariant: an ordering of Order | Item is not one of Order
    # fmt: on
    del narrowed, contravariant


def constraints() -> None:
    # fmt: off
    Check(lambda: Order.paid_at == None)  # expect-error[reportArgumentType, arg-type, return-value]: == None is UseIsNull, not a predicate; is_null()
    Check(lambda: Order.active is True)  # expect-error[reportArgumentType, arg-type, return-value, comparison-overlap]: `is True` is a bool, not a predicate
    Check(lambda: Order.status)  # expect-error[reportArgumentType, arg-type, return-value]: a bare column is not a predicate
    Index(lambda: (Order.status == PAID,))  # expect-error[reportArgumentType, arg-type, return-value]: a predicate is not an indexed column
    invariant(fields=lambda: (Order.status == PAID,))  # expect-error[reportArgumentType, arg-type, return-value]: a predicate is not a field
    Check(lambda: Order.created_at.desc())  # expect-error[reportArgumentType, arg-type, return-value]: an ordering is not a predicate
    invariant(fields=lambda: (Order.created_at.desc(),))  # expect-error[reportArgumentType, arg-type, return-value]: an ordering is not a field
    Index(lambda: [Order.status])  # expect-error[reportArgumentType, arg-type, return-value]: Index takes a tuple, not a list
    Index(lambda: Order.status)  # expect-error[reportArgumentType, arg-type, return-value]: Index takes a tuple, not a bare column
    Index(lambda: (Order.item,))  # expect-error[reportArgumentType, arg-type, return-value]: a relation is not an indexed column
    invariant(fields=lambda: (Order.item,))  # expect-error[reportArgumentType, arg-type, return-value]: a relation is not a field
    # fmt: on


def empty_tuples() -> None:
    # fmt: off
    Index(lambda: ())  # expect-error[reportArgumentType, arg-type, return-value]: an index names at least one column
    invariant(fields=lambda: ())  # expect-error[reportArgumentType, arg-type, return-value]: an invariant names at least one field
    # fmt: on


def values_instead_of_lambdas() -> None:
    # fmt: off
    Check(Order.status == PAID)  # expect-error[reportArgumentType, arg-type]: Check takes a lambda, not the predicate itself
    Index((Order.status,))  # expect-error[reportArgumentType, arg-type]: Index takes a lambda, not the tuple itself
    invariant(fields=(Order.status,))  # expect-error[reportArgumentType, arg-type]: fields= takes a lambda, not the tuple itself
    # fmt: on


class Ledger(Entity, table="ledgers"):
    id: Col[Id[Ledger]] = pk()
    balance: Col[int] = column()

    # fmt: off
    @invariant(fields=lambda: (Ledger.balance,))  # expect-error[reportArgumentType, reportUntypedFunctionDecorator, prop-decorator]: a property is not a method; mypy rejects any decorator above @property
    @property
    def non_negative(self) -> bool:
        return self.balance >= 0
    # fmt: on


class Account(Entity, table="accounts"):
    id: Col[Id[Account]] = pk()
    balance: Col[int] = column()

    # fmt: off
    @invariant(fields=lambda: (Account.balance,))  # expect-error[reportArgumentType, reportUntypedFunctionDecorator, type-var]: a coroutine function returns a coroutine, not a bool
    async def awaited(self) -> bool:
        return True

    @invariant(fields=lambda: (Account.balance,))  # expect-error[reportArgumentType, reportUntypedFunctionDecorator, type-var]: a generator function returns an iterator, not a bool
    def generated(self) -> Iterator[bool]:
        yield True

    @invariant(fields=lambda: (Account.balance,))  # expect-error[reportArgumentType, reportUntypedFunctionDecorator, type-var]: an async generator function returns an async iterator, not a bool
    async def generated_async(self) -> AsyncIterator[bool]:
        yield True

    @invariant(fields=lambda: (Account.balance,))  # expect-error[reportArgumentType, reportUntypedFunctionDecorator, type-var]: an invariant returns a bool, not None
    def returns_none(self) -> None:
        return None

    @invariant(fields=lambda: (Account.balance,))  # expect-error[reportArgumentType, reportUntypedFunctionDecorator, type-var]: a second required parameter: #91 calls the invariant with the instance only
    def takes_more(self, limit: int) -> bool:
        return self.balance <= limit

    @invariant(fields=lambda: (Account.balance,))  # expect-error[reportArgumentType, reportUntypedFunctionDecorator, type-var]: a staticmethod object is not a method of the instance
    @staticmethod
    def static_rule() -> bool:
        return True
    # fmt: on
