"""``ColumnRef`` / ``RelationRef``: how an AST node or an operation names a field without holding
its class-access object (#9 parts B1, C1, C2).

A frozen dataclass holding a ``Column`` would call ``Column.__eq__`` (a predicate builder) in its
own equality; ``ColumnRef`` compares the owner class, the field name and the nested ``part`` (a
path into an embedded value, #9 part C1) instead. ``RelationRef(owner, name)`` names a relation
the same way (part C2), and is never equal to a ``ColumnRef`` with the same owner and name. The
laws are in ``test_refs_laws.py``.
"""

import dataclasses

import pytest

from platina.core.expr.refs import ColumnRef, RelationRef
from tests.support.operations import ref_chain


class Order:
    pass


class Item:
    pass


class Money:
    pass


def test_column_ref_with_same_owner_and_name_is_equal():
    # when
    left, right = ColumnRef(Order, "status"), ColumnRef(Order, "status")
    # then
    assert left == right


def test_column_ref_with_same_owner_and_name_has_equal_hash():
    # when
    left, right = ColumnRef(Order, "status"), ColumnRef(Order, "status")
    # then
    assert hash(left) == hash(right)


@pytest.mark.parametrize(
    "other",
    [ColumnRef(Item, "status"), ColumnRef(Order, "number")],
    ids=["other-owner", "other-name"],
)
def test_column_ref_with_other_owner_or_name_is_not_equal(other):
    # when
    ref = ColumnRef(Order, "status")
    # then
    assert ref != other


def test_column_ref_fields_are_owner_then_name_then_part():
    # given
    part = ColumnRef(Money, "amount")
    # when
    ref = ColumnRef(owner=Order, name="total", part=part)
    # then
    assert (ref.owner, ref.name, ref.part) == (Order, "total", part)


def test_column_ref_part_defaults_to_none():
    # when
    ref = ColumnRef(Order, "status")
    # then
    assert ref.part is None


def test_nested_column_refs_with_equal_parts_are_equal():
    # when
    left = ColumnRef(Order, "total", ColumnRef(Money, "amount"))
    right = ColumnRef(Order, "total", ColumnRef(Money, "amount"))
    # then
    assert left == right


def test_nested_column_refs_with_equal_parts_have_equal_hashes():
    # when
    left = ColumnRef(Order, "total", ColumnRef(Money, "amount"))
    right = ColumnRef(Order, "total", ColumnRef(Money, "amount"))
    # then
    assert hash(left) == hash(right)


@pytest.mark.parametrize(
    "steps",
    [
        ((Order, "total"),),
        ((Order, "total"), (Money, "currency")),
        ((Order, "total"), (Item, "amount")),
        ((Order, "total"), (Money, "amount"), (Money, "amount")),
    ],
    ids=["no-part", "other-part-name", "other-part-owner", "deeper"],
)
def test_nested_column_ref_with_other_part_is_not_equal(steps):
    # given
    other = ref_chain(*steps)
    # when
    ref = ColumnRef(Order, "total", ColumnRef(Money, "amount"))
    # then
    assert ref != other


def test_column_ref_is_frozen():
    # given
    ref = ColumnRef(Order, "status")
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        ref.name = "number"  # type: ignore[misc]


def test_column_ref_declares_slots_for_its_three_fields():
    # when
    slots = ColumnRef.__slots__
    # then
    assert slots == ("owner", "name", "part")


# --------------------------------------------------------------------------- RelationRef


def test_relation_ref_with_same_owner_and_name_is_equal():
    # when
    left, right = RelationRef(Order, "items"), RelationRef(Order, "items")
    # then
    assert left == right


def test_relation_ref_with_same_owner_and_name_has_equal_hash():
    # when
    left, right = RelationRef(Order, "items"), RelationRef(Order, "items")
    # then
    assert hash(left) == hash(right)


@pytest.mark.parametrize(
    "other",
    [RelationRef(Item, "items"), RelationRef(Order, "user")],
    ids=["other-owner", "other-name"],
)
def test_relation_ref_with_other_owner_or_name_is_not_equal(other):
    # when
    ref = RelationRef(Order, "items")
    # then
    assert ref != other


def test_relation_ref_is_not_equal_to_a_column_ref_with_the_same_owner_and_name():
    # when
    ref = RelationRef(Order, "items")
    # then
    assert ref != ColumnRef(Order, "items")


def test_column_ref_is_not_equal_to_a_relation_ref_with_the_same_owner_and_name():
    # when
    ref = ColumnRef(Order, "items")
    # then
    assert ref != RelationRef(Order, "items")


def test_relation_ref_fields_are_owner_then_name():
    # when
    ref = RelationRef(owner=Order, name="items")
    # then
    assert (ref.owner, ref.name) == (Order, "items")


def test_relation_ref_is_frozen():
    # given
    ref = RelationRef(Order, "items")
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        ref.name = "user"  # type: ignore[misc]


def test_relation_ref_declares_slots_for_its_two_fields():
    # when
    slots = RelationRef.__slots__
    # then
    assert slots == ("owner", "name")
