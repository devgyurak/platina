"""``Column.path(field)``: a column inside an embedded value (#9 part C1, decision 4a).

``Order.total.path(Money.amount)`` is a new ``Column`` each call, whose reference nests
``Money.amount``'s in ``Order.total``'s. Rejected at the call with a ``UsageError`` naming the root
owner (``entity``) and the receiver's dotted field path (``field``): a path receiver (decision 2),
a receiver that is not an ``embedded(...)`` field, a nullable embedded value, a ``field`` that is
not a ``Column``, and a ``field`` of another class than the receiver's value class. The value class
is read as the checkers read it (``Annotated`` stripped, ``type`` aliases resolved). A path column
is as read-only as any column: a write names its dotted field.
"""

from decimal import Decimal

import pytest

from platina import Column, UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.fields import column_ref
from tests.support.entities import Order
from tests.support.events import OrderPaid
from tests.support.fields import Money, Price
from tests.support.operations import Meter, Nest, Outer, Wallet, expr_operand, untyped


def test_column_path_returns_a_column():
    # when
    path = Order.total.path(Money.amount)
    # then
    assert isinstance(path, Column)


def test_column_path_ref_nests_the_field_ref_in_the_receiver_ref():
    # given
    path = Order.total.path(Money.amount)
    # when
    ref = column_ref(path)
    # then
    assert ref == ColumnRef(Order, "total", ColumnRef(Money, "amount"))


def test_column_path_returns_a_new_column_each_call():
    # when
    first, second = Order.total.path(Money.amount), Order.total.path(Money.amount)
    # then
    assert first is not second


def test_column_path_called_twice_gives_equal_refs():
    # given
    first, second = Order.total.path(Money.amount), Order.total.path(Money.amount)
    # when
    refs = (column_ref(first), column_ref(second))
    # then
    assert refs[0] == refs[1]


def test_column_path_repr_names_the_dotted_path():
    # given
    path = Order.total.path(Money.amount)
    # when
    shown = repr(path)
    # then
    assert shown == "<Column Order.total.amount>"


def test_column_path_on_a_path_raises_usage_error_naming_the_dotted_field():
    # given
    path = Order.total.path(Money.amount)
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(path).path(Money.amount)
    assert (raised.value.entity, raised.value.field) == (Order, "total.amount")


def test_column_path_from_a_path_into_a_nested_value_raises_usage_error_naming_the_path():
    # given: Outer.inner is a Col[Money], so the path is a Column of a Money
    path = Nest.o.path(Outer.inner)
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(path).path(Money.amount)
    assert (raised.value.entity, raised.value.field) == (Nest, "o.inner")


@pytest.mark.parametrize(
    ("receiver", "name"),
    [(Meter.tagged_money, "tagged_money"), (Meter.money, "money")],
    ids=["annotated", "type-alias"],
)
def test_column_path_looks_through_annotated_and_type_aliases(receiver, name):
    # given
    path = receiver.path(Money.amount)
    # when
    ref = column_ref(path)
    # then
    assert ref == ColumnRef(Meter, name, ColumnRef(Money, "amount"))


def test_column_path_on_a_nullable_embedded_value_raises_usage_error_naming_the_field():
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Meter.maybe_money).path(Money.amount)
    assert (raised.value.entity, raised.value.field) == (Meter, "maybe_money")


def test_column_path_on_a_nullable_embedded_value_message_says_nullable():
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Meter.maybe_money).path(Money.amount)
    assert "nullable" in str(raised.value.args[0])


def test_column_path_attribute_assignment_raises_usage_error_naming_the_dotted_field():
    # given
    path = Order.total.path(Money.amount)
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(path).__platina_ref__ = None
    assert (raised.value.entity, raised.value.field) == (Order, "total.amount")


@pytest.mark.parametrize(
    ("receiver", "entity", "name"),
    [(Order.number, Order, "number"), (OrderPaid.total, OrderPaid, "total")],
    ids=["plain-column", "event-value-field"],
)
def test_column_path_on_a_field_that_is_not_embedded_raises_usage_error(receiver, entity, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        receiver.path(Money.amount)
    assert (raised.value.entity, raised.value.field) == (entity, name)


@pytest.mark.parametrize("field", ["amount", Decimal(1)], ids=["name", "value"])
def test_column_path_with_a_field_that_is_not_a_column_raises_usage_error(field):
    # when / then
    with pytest.raises(UsageError) as raised:
        Order.total.path(field)
    assert (raised.value.entity, raised.value.field) == (Order, "total")


def test_column_path_with_a_predicate_as_the_field_raises_usage_error():
    # given
    predicate = expr_operand("pred")
    # when / then
    with pytest.raises(UsageError) as raised:
        Order.total.path(untyped(predicate))
    assert (raised.value.entity, raised.value.field) == (Order, "total")


@pytest.mark.parametrize(
    "field", [Wallet.balance, Price.amount], ids=["entity-field", "other-value-field"]
)
def test_column_path_with_a_field_of_another_class_raises_usage_error(field):
    # when / then
    with pytest.raises(UsageError) as raised:
        Order.total.path(field)
    assert (raised.value.entity, raised.value.field) == (Order, "total")
