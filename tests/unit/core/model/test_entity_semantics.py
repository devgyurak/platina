"""What a built entity is: unset columns, equality and hash, repr, immutability (#9 part B2).

A column of a new entity without a value - an ``identity`` key, a server default, ``version``,
the parent key of an owned child - raises ``UsageError`` on a read (#76) and is equal only to a
column without a value (#54, ADR-0003 Decision 4). Equality compares the entity type and every
column value; the hash is the entity type and the primary key. Entities are identified by
identity, so they cannot be copied or pickled.
"""

import copy
import pickle
from decimal import Decimal

import pytest

from platina import UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.fields import Col, Column, column_ref
from tests.support.entities import (
    OTHER_ORDER_KEY,
    OTHER_USER_KEY,
    Counter,
    Item,
    Label,
    Order,
    Review,
    Tag,
    new_counter,
    new_item,
    new_label,
    new_order,
    new_orphan,
    new_slug,
    new_tag,
    raised_usage_error,
    read_field,
    reinit,
    renumbered,
)
from tests.support.fields import read_stored

# --------------------------------------------------------------------------- columns without a value


@pytest.mark.parametrize(
    ("make", "entity", "field"),
    [
        (new_counter, Counter, "id"),
        (new_order, Order, "version"),
        (new_order, Order, "created_at"),
        (new_item, Item, "order_id"),
    ],
    ids=["identity-key", "version", "server-default", "parent-fk"],
)
def test_entity_column_without_a_value_raises_usage_error_on_read(make, entity, field):
    # given
    instance = make()
    # when / then
    with pytest.raises(UsageError) as raised:
        read_field(instance, field)
    assert (raised.value.entity, raised.value.field) == (entity, field)


@pytest.mark.parametrize(
    ("make", "field", "phrase"),
    [
        (new_counter, "id", "after commit"),
        (new_order, "version", "inserted"),
        (new_order, "created_at", "server default"),
        (new_item, "order_id", "parent"),
    ],
    ids=["identity-key", "version", "server-default", "parent-fk"],
)
def test_entity_column_without_a_value_hint_names_why_it_has_none(make, field, phrase):
    # given
    instance = make()
    # when / then
    with pytest.raises(UsageError) as raised:
        read_field(instance, field)
    assert phrase in str(raised.value.hint)


def test_entity_parent_key_without_a_value_hint_names_the_parent_id():
    # given
    item = new_item()
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = item.order_id
    assert "order.id" in str(raised.value.hint)


def test_entity_parent_key_whose_parent_lambda_fails_still_raises_usage_error_on_read():
    # given
    orphan = new_orphan()
    # when / then
    with pytest.raises(UsageError) as raised:
        read_field(orphan, "order_id")
    assert (
        raised.value.entity.__name__,  # type: ignore[union-attr]
        raised.value.field,
        "the parent's `id`" in str(raised.value.hint),
    ) == ("Orphan", "order_id", True)


def test_entity_column_with_none_default_reads_none_not_unset():
    # given
    order = new_order(note=None)
    # when
    note = order.note
    # then
    assert note is None


# --------------------------------------------------------------------------- equality


def test_entity_with_equal_type_and_columns_is_equal():
    # when
    left, right = new_order(), new_order()
    # then
    assert left == right


@pytest.mark.parametrize(
    "make_other",
    [
        lambda: new_order(number="B-2"),
        lambda: new_order(note="gift"),
        lambda: new_order(amount=Decimal(2)),
        lambda: new_order(user_id=OTHER_USER_KEY),
        lambda: new_order(key=OTHER_ORDER_KEY),
    ],
    ids=["plain-column", "defaulted-column", "embedded-value", "fk", "key"],
)
def test_entity_with_another_column_value_is_not_equal(make_other):
    # given
    order = new_order()
    # when
    other = make_other()
    # then
    assert order != other


def test_entity_is_not_equal_to_another_entity_type_with_the_same_columns():
    # when
    equal = new_tag() == new_label()
    # then
    assert not equal


def test_entity_eq_against_another_entity_type_returns_not_implemented():
    # when
    result = Tag.__eq__(new_tag(), new_label())
    # then
    assert result is NotImplemented


@pytest.mark.parametrize("other", [1, None, "A-1"], ids=["int", "none", "str"])
def test_entity_is_not_equal_to_a_non_entity(other):
    # given
    order = new_order()
    # when
    equal = order == other
    # then
    assert equal is False


@pytest.mark.parametrize(
    "make",
    [new_counter, new_item, new_order],
    ids=["identity-key", "parent-fk", "version-and-server-default"],
)
def test_entity_columns_without_a_value_on_both_sides_are_equal(make):
    # when
    left, right = make(), make()
    # then
    assert left == right


def test_entity_with_identity_key_and_another_column_value_is_not_equal():
    # when
    left, right = new_counter(name="hits"), new_counter(name="misses")
    # then
    assert left != right


def test_entity_eq_between_entity_types_with_unset_columns_does_not_raise():
    # given
    counter, order = new_counter(), new_order()
    # when
    equal = counter == order
    # then
    assert equal is False


# --------------------------------------------------------------------------- hash


def test_entity_equal_entities_have_equal_hashes():
    # when
    left, right = new_order(), new_order()
    # then
    assert hash(left) == hash(right)


def test_entity_hash_follows_type_and_key_not_other_columns():
    # when
    left, right = new_order(number="A-1"), new_order(number="B-2")
    # then
    assert hash(left) == hash(right)


def test_entity_hash_tells_two_entities_with_one_key_apart():
    # given
    key = OTHER_ORDER_KEY
    # when
    tag, label = Tag.stub(id=key), Label.stub(id=key)
    # then
    assert (hash(tag) == hash(label), hash(tag) == hash(Tag.stub(id=key))) == (False, True)


def test_entity_hash_uses_the_key_declared_after_other_columns():
    # when
    left, right = new_slug(label="a"), new_slug(label="b")
    # then
    assert hash(left) == hash(right)


def test_entity_hash_of_new_identity_key_entity_raises_usage_error():
    # given
    counter = new_counter()
    # when / then
    with pytest.raises(UsageError) as raised:
        hash(counter)
    assert raised.value.entity is Counter


def test_entity_with_uuid7_key_is_a_set_member():
    # given
    order = new_order()
    # when
    members = {order, new_order()}
    # then
    assert members == {order}


# --------------------------------------------------------------------------- repr


def test_entity_repr_names_class_and_columns_in_declaration_order_with_unset_marked():
    # given
    order = new_order()
    # when
    text = repr(order)
    # then
    assert text == (
        "Order(id=UUID('01890000-0000-7000-8000-000000000001'), number='A-1', note=None, "
        "total=Money(amount=Decimal('1'), currency='KRW'), "
        "user_id=UUID('01890000-0000-7000-8000-0000000000a1'), version=<unset>, "
        "created_at=<unset>)"
    )


def test_entity_repr_shows_an_unset_identity_key():
    # given
    counter = new_counter(name="hits")
    # when
    text = repr(counter)
    # then
    assert text == "Counter(id=<unset>, name='hits')"


# --------------------------------------------------------------------------- immutability


@pytest.mark.parametrize(
    "name", ["number", "version", "extra"], ids=["column", "unset-column", "undeclared"]
)
def test_entity_attribute_assignment_raises_usage_error(name):
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        setattr(order, name, 1)
    assert (raised.value.entity, raised.value.field) == (Order, name)


def test_entity_object_setattr_on_a_field_raises_usage_error():
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        object.__setattr__(order, "number", "B-2")
    assert (raised.value.entity, raised.value.field) == (Order, "number")


def test_entity_field_deletion_raises_usage_error():
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        del order.number  # type: ignore[misc]
    assert (raised.value.entity, raised.value.field) == (Order, "number")


def test_entity_failed_assignment_leaves_the_value_unchanged():
    # given
    order = new_order(number="A-1")
    raised_usage_error(lambda: object.__setattr__(order, "number", "B-2"))
    # when
    number = order.number
    # then
    assert number == "A-1"


def test_entity_init_called_again_on_a_built_entity_raises_usage_error():
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        reinit(order, number="B-2")
    assert raised.value.entity is Order


def test_entity_init_called_again_leaves_the_values_unchanged():
    # given
    order = new_order()
    before = repr(order)
    raised_usage_error(lambda: reinit(order, number="B-2"))
    # when
    after = repr(order)
    # then
    assert after == before


# --------------------------------------------------------------------------- copying


@pytest.mark.parametrize(
    "duplicate",
    [copy.copy, copy.deepcopy, pickle.dumps, copy.replace, renumbered],
    ids=["copy", "deepcopy", "pickle", "replace", "replace-field"],
)
def test_entity_copy_raises_usage_error(duplicate):
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        duplicate(order)
    assert raised.value.entity is Order


@pytest.mark.parametrize(
    "duplicate",
    [copy.copy, copy.deepcopy, pickle.dumps, copy.replace, renumbered],
    ids=["copy", "deepcopy", "pickle", "replace", "replace-field"],
)
def test_entity_copy_message_says_entities_are_identified_by_identity(duplicate):
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        duplicate(order)
    assert "identity" in raised.value.args[0]


@pytest.mark.parametrize(
    "duplicate",
    [copy.copy, copy.deepcopy, pickle.dumps, copy.replace, renumbered],
    ids=["copy", "deepcopy", "pickle", "replace", "replace-field"],
)
def test_entity_copy_error_has_a_hint(duplicate):
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        duplicate(order)
    assert raised.value.hint is not None


# --------------------------------------------------------------------------- claims


def test_entity_class_access_returns_column():
    # when
    accessed = Order.number
    # then
    assert isinstance(accessed, Column)


def test_entity_class_access_returns_same_column_each_time():
    # when
    first, second = Order.number, Order.number
    # then
    assert first is second


def test_entity_column_ref_names_the_entity_and_field():
    # when
    ref = column_ref(Order.number)
    # then
    assert ref == ColumnRef(Order, "number")


def test_entity_bare_col_annotation_gets_a_descriptor():
    # when
    declared = Review.__dict__["text"]
    # then
    assert isinstance(declared, Col)


def test_entity_col_is_claimed_once():
    # given
    field = Order.__dict__["number"]
    # when / then
    with pytest.raises(UsageError):
        field.claim(read_stored)
