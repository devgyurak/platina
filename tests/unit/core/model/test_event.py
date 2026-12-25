"""``@event(aggregate=...)``: a keyword-only, frozen, unordered class over ``Col`` fields (#9 B2).

``aggregate`` is stored and never called here (the engine reads it at commit). Event fields are
bare ``Col[T]``: Phase 1a has no field defaults, so any ``= ...`` on a field is a ``UsageError``
when the class is decorated. Events are equal and hashed by their fields within one class, and
not ordered. The rules an event shares with ``@value`` pending a maintainer decision are in
``test_event_rules.py``.
"""

import inspect
from decimal import Decimal
from typing import Any

import pytest

from platina import UsageError, event
from platina.core.expr.refs import ColumnRef
from platina.core.model.fields import Column, column_ref
from tests.support.events import (
    OTHER_ORDER_KEY,
    OrderPaid,
    aggregate_of,
    declare_bare_event,
    declare_event_with_failing_aggregate,
    declare_event_with_field,
    paid,
    refunded,
)
from tests.support.fields import Money, parameter_shapes
from tests.support.operations import untyped

# --------------------------------------------------------------------------- declaration


def test_event_aggregate_is_not_called_at_decoration():
    # when
    declared = declare_event_with_failing_aggregate()
    # then
    assert declared.__name__ == "Shipped"


def test_event_stores_aggregate_unevaluated():
    # given
    aggregate = aggregate_of(OrderPaid)
    # when
    target = aggregate()
    # then
    assert target is OrderPaid.order_id


def test_event_decorator_without_parentheses_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        declare_bare_event()


@pytest.mark.parametrize(
    "line",
    [
        "amount: Col[Decimal] = column()",
        "amount: Col[Decimal] = column(default=Decimal(1))",
        "amount: Col[Decimal] = Decimal(1)",
    ],
    ids=["column", "column-default", "plain-default"],
)
def test_event_field_with_any_assignment_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_with_field(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]


def test_event_class_access_returns_column():
    # when
    accessed = OrderPaid.order_id
    # then
    assert isinstance(accessed, Column)


def test_event_column_ref_names_the_event_and_field():
    # when
    ref = column_ref(OrderPaid.order_id)
    # then
    assert ref == ColumnRef(OrderPaid, "order_id")


# --------------------------------------------------------------------------- constructor


def test_event_signature_is_keyword_only_in_declaration_order():
    # when
    shapes = parameter_shapes(OrderPaid)
    # then
    assert shapes == [
        ("order_id", inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.empty),
        ("total", inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.empty),
    ]


@pytest.mark.parametrize(
    "build",
    [
        lambda: OrderPaid(OTHER_ORDER_KEY, Money(amount=Decimal(1))),  # type: ignore[misc]
        lambda: OrderPaid(order_id=OTHER_ORDER_KEY),  # type: ignore[call-arg]
        lambda: OrderPaid(order_id=OTHER_ORDER_KEY, total=Money(amount=Decimal(1)), at=1),  # type: ignore[call-arg]
    ],
    ids=["positional", "missing", "unknown-keyword"],
)
def test_event_constructor_misuse_raises_type_error_naming_the_class(build):
    # when / then
    with pytest.raises(TypeError, match=r"^OrderPaid\("):
        build()


def test_event_constructor_stores_the_given_values():
    # given
    event = paid(key=OTHER_ORDER_KEY, amount=Decimal(2))
    # when
    stored = (event.order_id, event.total)
    # then
    assert stored == (OTHER_ORDER_KEY, Money(amount=Decimal(2)))


# --------------------------------------------------------------------------- value semantics


def test_event_with_equal_fields_is_equal():
    # when
    left, right = paid(), paid()
    # then
    assert left == right


def test_event_with_equal_fields_has_equal_hash():
    # when
    left, right = paid(), paid()
    # then
    assert hash(left) == hash(right)


@pytest.mark.parametrize(
    "other",
    [paid(key=OTHER_ORDER_KEY), paid(amount=Decimal(2))],
    ids=["other-key", "other-embedded-value"],
)
def test_event_with_another_field_value_is_not_equal(other):
    # when
    event = paid()
    # then
    assert event != other


def test_event_is_not_equal_to_another_event_class_with_the_same_fields():
    # when
    equal = paid() == refunded()
    # then
    assert not equal


def test_event_eq_against_another_class_returns_not_implemented():
    # when
    result = OrderPaid.__eq__(paid(), refunded())
    # then
    assert result is NotImplemented


def test_event_is_not_ordered():
    # given
    left, right = paid(), paid(amount=Decimal(2))
    # when / then
    with pytest.raises(TypeError):
        _ = left < right  # type: ignore[operator]


def test_event_repr_names_class_and_fields_in_order():
    # given
    event = paid()
    # when
    text = repr(event)
    # then
    assert text == (
        "OrderPaid(order_id=UUID('01890000-0000-7000-8000-000000000001'), "
        "total=Money(amount=Decimal('1'), currency='KRW'))"
    )


# --------------------------------------------------------------------------- immutability


@pytest.mark.parametrize("name", ["total", "extra"], ids=["field", "undeclared"])
def test_event_attribute_assignment_raises_usage_error(name):
    # given
    event = paid()
    # when / then
    with pytest.raises(UsageError) as raised:
        setattr(event, name, 1)
    assert (raised.value.entity, raised.value.field) == (OrderPaid, name)


def test_event_field_deletion_raises_usage_error():
    # given
    event = paid()
    # when / then
    with pytest.raises(UsageError) as raised:
        del event.total  # type: ignore[misc]
    assert (raised.value.entity, raised.value.field) == (OrderPaid, "total")


def test_event_init_called_again_message_says_an_event():
    # given
    event = paid()
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(event).__init__()
    assert raised.value.args[0] == "OrderPaid.__init__ was called on an event that is already built"


def test_ordered_is_true_or_false():
    # given
    wrong: Any = "no"
    # when / then
    with pytest.raises(UsageError, match=r"@event\(ordered='no'\) of Noted is not True or False"):
        event(aggregate=wrong, ordered=wrong)(type("Noted", (), {}))
