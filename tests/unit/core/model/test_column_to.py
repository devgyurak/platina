"""``Column.to(value)``: a whole-value write as an ``Op`` (#9 part C1).

Allowed on a plain column, a column with a server default, an ``fk``, a whole embedded value and
``None`` on a nullable column. Rejected at the call with a ``UsageError`` naming the root owner
(``entity``) and the dotted field path (``field``): an operand that is an ``Expr`` (a column, a
path, a predicate), a path receiver (decision 4b: write the whole value), a parent key (decision 6:
a child never moves), a key, ``version_column()``, a field of a ``@value`` or an ``@event`` (only
an entity's row is written; decision 1 of C1's review) and a column whose field was deleted from
its class after the column was taken. Whether ``value`` is a ``T`` is part D.
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from platina import UsageError
from platina.core.changes.types import build_op
from platina.core.expr.refs import ColumnRef
from tests.support.entities import ORDER_KEY, USER_KEY, Counter, Item, Order
from tests.support.events import OrderPaid
from tests.support.fields import Money
from tests.support.operations import column_of_deleted_field, expr_operand, untyped


@pytest.mark.parametrize(
    ("column", "value", "name"),
    [
        (Order.number, "A-2", "number"),
        (Order.created_at, datetime(2026, 11, 30, tzinfo=UTC), "created_at"),
        (Order.user_id, USER_KEY, "user_id"),
        (Order.total, Money(amount=Decimal(2)), "total"),
        (Order.note, None, "note"),
    ],
    ids=["plain", "server-default", "fk", "whole-embedded", "none-on-nullable"],
)
def test_column_to_returns_a_to_op_on_the_column_ref(column, value, name):
    # when
    op = column.to(value)
    # then
    assert op == build_op(ColumnRef(Order, name), "to", value)


@pytest.mark.parametrize("kind", ["column", "path", "pred"])
def test_column_to_with_an_expr_operand_raises_usage_error_naming_the_field(kind):
    # given
    operand = expr_operand(kind)
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Order.number).to(operand)
    assert (raised.value.entity, raised.value.field) == (Order, "number")


def test_column_to_on_a_path_raises_usage_error_naming_the_dotted_field():
    # given
    path = Order.total.path(Money.amount)
    # when / then
    with pytest.raises(UsageError) as raised:
        path.to(Decimal(1))
    assert (raised.value.entity, raised.value.field) == (Order, "total.amount")


def test_column_to_on_a_path_hint_names_the_whole_value_write():
    # given
    path = Order.total.path(Money.amount)
    # when / then
    with pytest.raises(UsageError) as raised:
        path.to(Decimal(1))
    assert "`Order.total.to(" in str(raised.value.hint)


def test_column_to_on_a_parent_key_raises_usage_error_naming_the_field():
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Item.order_id).to(ORDER_KEY)
    assert (raised.value.entity, raised.value.field) == (Item, "order_id")


def test_column_to_on_a_parent_key_hint_says_remove():
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Item.order_id).to(ORDER_KEY)
    assert "remove" in str(raised.value.hint)


@pytest.mark.parametrize(
    ("column", "value", "entity", "name"),
    [
        (Order.id, ORDER_KEY, Order, "id"),
        (Counter.id, 1, Counter, "id"),
        (Order.version, 2, Order, "version"),
    ],
    ids=["uuid7-key", "identity-key", "version"],
)
def test_column_to_on_a_key_or_version_raises_usage_error_naming_the_field(
    column, value, entity, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        column.to(value)
    assert (raised.value.entity, raised.value.field) == (entity, name)


@pytest.mark.parametrize(
    ("column", "value", "owner", "name"),
    [
        (Money.amount, Decimal(1), Money, "amount"),
        (OrderPaid.total, Money(amount=Decimal(1)), OrderPaid, "total"),
    ],
    ids=["value-field", "event-field"],
)
def test_column_to_on_a_field_of_a_value_or_event_raises_usage_error_naming_the_field(
    column, value, owner, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        column.to(value)
    assert (raised.value.entity, raised.value.field) == (owner, name)


def test_column_to_on_a_field_of_a_value_message_says_it_is_not_an_entity():
    # when / then
    with pytest.raises(UsageError, match="not an entity"):
        Money.amount.to(Decimal(1))


def test_column_to_on_a_field_of_an_event_hint_says_build_a_new_one():
    # when / then
    with pytest.raises(UsageError) as raised:
        OrderPaid.total.to(Money(amount=Decimal(1)))
    assert "build a new OrderPaid" in str(raised.value.hint)


def test_column_to_on_a_field_of_an_event_hint_says_nothing_of_embedded_values():
    """An event is never embedded: the hint does not tell how to write an embedded value."""
    # when / then
    with pytest.raises(UsageError) as raised:
        OrderPaid.total.to(Money(amount=Decimal(1)))
    assert raised.value.hint == "build a new OrderPaid with its constructor"


def test_column_to_of_an_operand_on_a_field_of_a_value_reports_not_an_entity_first():
    # when / then
    with pytest.raises(UsageError, match="not an entity"):
        untyped(Money.amount).to(Order.number)


def test_column_to_on_a_field_deleted_from_its_class_raises_usage_error_naming_the_field():
    # given
    box, column = column_of_deleted_field()
    # when / then
    with pytest.raises(UsageError) as raised:
        column.to(1)
    assert (raised.value.entity, raised.value.field) == (box, "inner")
