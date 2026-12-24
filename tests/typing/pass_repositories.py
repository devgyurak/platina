"""Accepted uses of ``Repository`` / ``Finder`` and of refs (#11, design 4.3)."""

from decimal import Decimal
from typing import assert_type
from uuid import UUID

from platina import Col, Column, Entity, Finder, Id, Repository, column, embedded, pk, value
from platina.core.model.repository import BoundFinder


@value
class Money:
    amount: Col[Decimal]


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    number: Col[str] = column(unique=True)
    note: Col[str | None] = column(default=None)
    total: Col[Money] = embedded(prefix="total_")


type Alias = Order


class OrderRepo(Repository[Order]):
    by_id = Finder(Order.id)
    by_number = Finder(Order.number)
    by_note = Finder(Order.note)
    by_amount = Finder(Order.total.path(Money.amount))


orders = OrderRepo()


def finders(id: Id[Order]) -> None:
    assert_type(OrderRepo.by_number, Finder[Order, str])
    assert_type(orders.by_number("A-1"), Order)
    assert_type(orders.by_id(id), Order)
    assert_type(orders.by_amount(Decimal(5)), Order)
    assert_type(Finder(Order.number), Finder[Order, str])


def refs(id: Id[Order], raw: UUID) -> None:
    assert_type(Order.ref(id), Order)
    assert_type(Order.ref(raw, expected_version=3), Order)
    # A ref is an Order for the checkers: reading it is a run-time error (UnloadedReference).
    assert_type(Order.ref(id).number, str)
    assert_type(Order.number, Column[Order, str])


# --------------------------------------------------------------------------- gaps (design 8.2)
# Both checkers accept these; each is a UsageError at run time.


def gaps() -> None:
    assert_type(OrderRepo.by_note, Finder[Order, str | None])
    bound: BoundFinder[Order, str | None] = orders.by_note
    assert_type(bound(None), Order)  # no row equals NULL
    assert_type(Finder(Money.amount), Finder[Money, Decimal])  # not a column of an entity
    assert_type(Finder(Order.total), Finder[Order, Money])  # a whole embedded value


class Special(OrderRepo): ...


class Base[E: Entity](Repository[E]): ...


class Aliased(Repository[Alias]): ...
