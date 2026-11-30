"""Building an entity: the keyword constructor and the key from the active ID source (#9 B2).

``Order(...)`` is keyword-only. Generated keys, ``version_column()``, server defaults and the
parent key of an owned child are not parameters (ADR-0003 Decision 2). Building any entity
needs an active ID source, an ``identity``-key entity included (ADR-0002 Decision 4); every
entity here is built by a ``tests/support/entities.py`` builder inside ``installed(...)``.
"""

import inspect
from decimal import Decimal
from uuid import UUID

import pytest

from platina import UsageError
from tests.support.entities import (
    ORDER_KEY,
    OTHER_ORDER_KEY,
    USER_KEY,
    Counter,
    Item,
    Order,
    Review,
    build_two,
    call_inside_source,
    call_order,
    new_order,
    plain_counter,
    plain_order,
    sequence_source,
)
from tests.support.fields import Money, parameter_shapes

REQUIRED = inspect.Parameter.empty
KW = inspect.Parameter.KEYWORD_ONLY

# --------------------------------------------------------------------------- constructor


def test_entity_constructor_with_positional_argument_raises_type_error_naming_the_class():
    # when / then
    with pytest.raises(TypeError, match=r"^Order\("):
        call_order("A-1")


def test_entity_constructor_without_required_argument_raises_type_error_naming_the_class():
    # when / then
    with pytest.raises(TypeError, match=r"^Order\("):
        call_inside_source(Order, number="A-1")


def test_entity_constructor_with_unknown_keyword_raises_type_error_naming_the_class():
    # when / then
    with pytest.raises(TypeError, match=r"^Order\("):
        call_order(rate=1)


@pytest.mark.parametrize(
    "extra",
    [{"id": ORDER_KEY}, {"version": 1}, {"created_at": None}],
    ids=["pk", "version", "server-default"],
)
def test_entity_constructor_rejects_a_field_that_is_not_a_parameter(extra):
    # when / then
    with pytest.raises(TypeError, match=r"^Order\("):
        call_order(**extra)


def test_entity_constructor_rejects_the_parent_key_of_an_owned_child():
    # when / then
    with pytest.raises(TypeError, match=r"^Item\("):
        call_inside_source(
            Item, order_id=ORDER_KEY, sku="S", price=Money(amount=Decimal(1)), position=1
        )


def test_entity_signature_lists_the_parameters_in_declaration_order():
    # when
    shapes = parameter_shapes(Order)
    # then
    assert shapes == [
        ("number", KW, REQUIRED),
        ("note", KW, None),
        ("total", KW, REQUIRED),
        ("user_id", KW, REQUIRED),
    ]


def test_entity_signature_of_an_owned_child_leaves_out_the_parent_key():
    # when
    shapes = parameter_shapes(Item)
    # then
    assert shapes == [("sku", KW, REQUIRED), ("price", KW, REQUIRED), ("position", KW, REQUIRED)]


def test_entity_signature_has_fk_required_fk_default_optional_and_bare_col_required():
    # when
    shapes = parameter_shapes(Review)
    # then
    assert shapes == [("order_id", KW, REQUIRED), ("author_id", KW, None), ("text", KW, REQUIRED)]


def test_entity_constructor_stores_the_given_values():
    # given
    order = new_order(number="A-7", note="gift", amount=Decimal(3))
    # when
    stored = (order.number, order.note, order.total, order.user_id)
    # then
    assert stored == ("A-7", "gift", Money(amount=Decimal(3)), USER_KEY)


def test_entity_constructor_fills_an_omitted_default():
    # given
    order = new_order()
    # when
    note = order.note
    # then
    assert note is None


# --------------------------------------------------------------------------- the ID source


def test_entity_built_without_an_active_source_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        plain_order()
    assert raised.value.entity is Order


def test_entity_with_identity_key_built_without_an_active_source_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        plain_counter()
    assert raised.value.entity is Counter


def test_entity_built_without_an_active_source_message_is_adr_0002s():
    # when / then
    with pytest.raises(UsageError) as raised:
        plain_order()
    assert (
        "`Order(...)` needs an active ID source: call it inside a use case or step, "
        "or use `Order.stub()` in tests"
    ) in str(raised.value)


def test_entity_uuid7_key_is_drawn_from_the_active_source():
    # when
    order = new_order(key=ORDER_KEY)
    # then
    assert order.id == ORDER_KEY


def test_entity_uuid7_key_is_read_back_as_a_plain_uuid():
    # given
    order = new_order(key=ORDER_KEY)
    # when
    key = order.id
    # then
    assert type(key) is UUID


def test_entity_draws_one_key_per_entity_in_order():
    # given
    source = sequence_source(ORDER_KEY, OTHER_ORDER_KEY)
    # when
    first, second = build_two(plain_order, source)
    # then
    assert (first.id, second.id) == (ORDER_KEY, OTHER_ORDER_KEY)
