"""``Op[O]``: a field operation as data (#9 part C1).

A frozen, slotted dataclass over ``(ref, kind, value)`` with structural equality and hash. Only
``Column.to()`` / ``Column.add()`` build one in user code (``test_column_to.py``,
``test_column_add.py``), through the core's ``build_op``; here ``build_op`` is called directly to
pin the shape. ``Op()``, ``Op(...)``, ``dataclasses.replace`` and ``copy.replace`` raise ``TypeError``: construction
is non-public (#9 decision 3), and the checkers see ``__init__(self, never: Never, /)``. A write to an undeclared
attribute is not pinned: its exception type differs between CPython 3.14 patch releases (#95).
"""

import copy
import dataclasses
import pickle
from decimal import Decimal

import pytest

import platina
from platina.core.changes.types import Op, build_op
from platina.core.expr.refs import ColumnRef
from tests.support.entities import Order
from tests.support.fields import Money
from tests.support.operations import Wallet, untyped

REF = ColumnRef(Order, "number")


def test_op_with_same_ref_kind_and_value_is_equal():
    # when
    left, right = build_op(REF, "to", "A-2"), build_op(ColumnRef(Order, "number"), "to", "A-2")
    # then
    assert left == right


def test_op_with_same_ref_kind_and_value_has_equal_hash():
    # when
    left, right = build_op(REF, "to", "A-2"), build_op(ColumnRef(Order, "number"), "to", "A-2")
    # then
    assert hash(left) == hash(right)


@pytest.mark.parametrize(
    ("ref", "kind", "value"),
    [
        (ColumnRef(Order, "note"), "to", "A-2"),
        (REF, "add", "A-2"),
        (REF, "to", "A-3"),
    ],
    ids=["other-ref", "other-kind", "other-value"],
)
def test_op_with_other_ref_kind_or_value_is_not_equal(ref, kind, value):
    # given
    op = build_op(REF, "to", "A-2")
    # when
    other = build_op(ref, kind, value)
    # then
    assert op != other


def test_op_fields_are_ref_then_kind_then_value():
    # when
    op = build_op(REF, "add", 1)
    # then
    assert (op.ref, op.kind, op.value) == (REF, "add", 1)


def test_op_is_frozen():
    # given
    op = build_op(REF, "to", "A-2")
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        op.value = "A-3"  # type: ignore[misc]


def test_op_called_directly_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        untyped(Op)(REF, "to", 1)


def test_op_called_without_arguments_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        untyped(Op)()


def test_op_called_with_one_argument_raises_type_error_naming_the_builders():
    # when / then
    with pytest.raises(TypeError, match="no public constructor"):
        untyped(Op)(REF)


def test_op_replaced_through_dataclasses_raises_type_error():
    # given
    op = build_op(REF, "to", 1)
    # when / then
    with pytest.raises(TypeError):
        dataclasses.replace(op, kind="add")


def test_op_replaced_through_copy_raises_type_error():
    # given
    op = build_op(REF, "to", 1)
    # when / then
    with pytest.raises(TypeError):
        copy.replace(untyped(op), kind="add")


def test_op_declares_slots_for_its_three_fields():
    # when
    slots = Op.__slots__
    # then
    assert slots == ("ref", "kind", "value")


def test_op_is_not_exported_from_platina():
    # when
    exported = vars(platina)
    # then
    assert "Op" not in exported


@pytest.mark.parametrize(
    "op",
    [Order.number.to("A-2"), Wallet.balance.path(Money.amount).add(Decimal(1))],
    ids=["column", "path"],
)
def test_op_pickle_round_trip_is_equal(op):
    """What is serialised is the operation, not the class access (maintainer, 2026-12-01)."""
    # when
    restored = pickle.loads(pickle.dumps(op))
    # then
    assert restored == op
