"""``Repository[E]`` and ``Finder``: a ref by a column's value (#11, design 4.3)."""

from decimal import Decimal
from typing import Any, TypeVar, cast

import pytest

from platina import Entity, Finder, Repository, UnloadedReference, UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.repository import finder_ref
from platina.core.snapshot.storage import RefRow, state_of
from tests.support.comparisons import Stamped
from tests.support.entities import ORDER_KEY, Order, Tag, read_field
from tests.support.fields import Money
from tests.support.repositories import (
    Alias,
    Mixin,
    OrderRepo,
    declare_repository_of_another_entity,
    declare_repository_without_an_entity,
)

ORDERS = OrderRepo()


def test_a_finder_call_gives_a_ref_by_its_column():
    # when
    ref = ORDERS.by_number("A-1")
    # then
    assert type(ref) is Order
    assert state_of(ref) == RefRow(ColumnRef(Order, "number"), "A-1")


def test_a_finder_by_a_path_gives_a_ref_by_the_part():
    # when
    state = state_of(ORDERS.by_amount(Decimal(5)))
    # then
    assert state == RefRow(ColumnRef(Order, "total", ColumnRef(Money, "amount")), Decimal(5))


def test_reading_a_finder_ref_names_the_finder_s_column():
    # given
    ref = ORDERS.by_number("A-1")
    # when / then
    with pytest.raises(UnloadedReference, match=r"a Finder ref of Order\.number\. A ref") as raised:
        read_field(ref, "note")
    assert "A-1" not in str(raised.value)


@pytest.mark.parametrize(
    ("make", "text"),
    [
        (lambda: ORDERS.by_number("A-1"), "<Order ref: number='A-1'>"),
        (lambda: ORDERS.by_amount(Decimal(5)), "<Order ref: total.amount=Decimal('5')>"),
    ],
    ids=["column", "path"],
)
def test_repr_of_a_finder_ref_shows_the_column_and_value(make, text):
    # when
    shown = repr(make())
    # then
    assert shown == text


def test_a_finder_read_from_the_class_is_the_finder():
    # when
    finder = OrderRepo.by_number
    # then
    assert isinstance(finder, Finder)
    assert finder_ref(finder) == ColumnRef(Order, "number")


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (42, r"the Finder of Order\.number takes a value of type str, not int"),
        (None, r"the Finder of Order\.number got None"),
    ],
    ids=["type", "none"],
)
def test_a_finder_call_with_a_wrong_value_raises_usage_error(value, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        ORDERS.by_number(value)


def test_a_finder_of_a_nullable_column_takes_no_none():
    # when / then
    with pytest.raises(UsageError, match=r"the Finder of Order\.note got None"):
        ORDERS.by_note(None)


@pytest.mark.parametrize(
    ("column", "message"),
    [
        ("number", "takes a column, not str"),
        (Money.amount, "a field of the @value Money"),
        (Stamped.ledger_id, "a field of the @event Stamped"),
        (Order.total, r"Order\.total is a whole embedded value"),
    ],
    ids=["string", "value-field", "event-field", "embedded"],
)
def test_a_finder_of_something_else_raises_usage_error(column, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        Finder(cast(Any, column))


def test_a_repository_with_a_finder_of_another_entity_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match=r"by_label finds by Tag\.label, but \S+ is a Repo"):
        declare_repository_of_another_entity()


@pytest.mark.parametrize(
    "bases",
    [
        (Repository,),
        (Repository[Any],),
        (OrderRepo,),
        (Repository[Order], Mixin),
        (Repository[TypeVar("E")],),
        (Repository[Alias],),
    ],
    ids=["bare", "any", "subclass", "mixin", "generic", "alias"],
)
def test_a_repository_that_does_not_name_one_entity_raises_usage_error(bases):
    # when / then
    with pytest.raises(UsageError, match="does not name the entity"):
        declare_repository_without_an_entity(*bases)


def test_a_repository_of_entity_itself_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match="Entity is the base of entities"):
        declare_repository_without_an_entity(Repository[Entity])


def test_a_repository_adds_no_storage_of_its_own():
    # when
    slots = Repository.__slots__
    # then
    assert slots == ()


def test_finder_refs_of_two_columns_are_different_requests():
    # when
    states = state_of(Tag.ref(ORDER_KEY)), state_of(ORDERS.by_number("A-1"))
    # then
    assert states[0] != states[1]
