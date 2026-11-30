"""``ColumnRef``: how an AST node names a column without holding a ``Column`` (#9 part B1).

A frozen dataclass holding a ``Column`` would call ``Column.__eq__`` (a predicate builder) in its
own equality; ``ColumnRef`` compares the owner class and the field name instead.
"""

import dataclasses

import pytest

from platina.core.expr.refs import ColumnRef


class Order:
    pass


class Item:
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


def test_column_ref_fields_are_owner_then_name():
    # when
    ref = ColumnRef(owner=Order, name="status")
    # then
    assert (ref.owner, ref.name) == (Order, "status")


def test_column_ref_is_frozen():
    # given
    ref = ColumnRef(Order, "status")
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        ref.name = "number"  # type: ignore[misc]


def test_column_ref_declares_slots_for_its_two_fields():
    # when
    slots = ColumnRef.__slots__
    # then
    assert slots == ("owner", "name")
