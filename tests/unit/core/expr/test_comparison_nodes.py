"""The comparison nodes ``Param``, ``Compare``, ``IsNull`` and ``InValues`` (#9 part D).

Frozen, slotted dataclasses below ``Node`` with structural equality and hash: ``Param(value)``,
``Compare(op, left, right)`` with ``op`` one of ``eq ne lt le gt ge``, ``left`` a ``ColumnRef``
and ``right`` a ``ColumnRef`` or a ``Param``, ``IsNull(ref, negated)`` and ``InValues(ref,
values)`` with a tuple of ``Param``. They name a ``ColumnRef``, never a ``Column``, and are no
operand marker (ADR-0012 point 4). A node holding an unhashable value has no hash.
"""

import dataclasses

import pytest

from platina.core.expr.nodes import Compare, InValues, IsNull, Node, Param
from platina.core.expr.operand import Expr
from platina.core.expr.refs import ColumnRef
from tests.support.comparisons import Ledger, Sheet

REF = ColumnRef(Sheet, "count")
OTHER = ColumnRef(Ledger, "count")


@pytest.mark.parametrize("node_class", [Param, Compare, IsNull, InValues])
def test_comparison_node_class_is_a_node(node_class):
    # when
    derived = issubclass(node_class, Node)
    # then
    assert derived


@pytest.mark.parametrize("node_class", [Param, Compare, IsNull, InValues])
def test_comparison_node_class_is_not_an_operand_marker(node_class):
    # when
    derived = issubclass(node_class, Expr)
    # then
    assert not derived


@pytest.mark.parametrize(
    ("node_class", "slots"),
    [
        (Param, ("value",)),
        (Compare, ("op", "left", "right")),
        (IsNull, ("ref", "negated")),
        (InValues, ("ref", "values")),
    ],
    ids=["param", "compare", "is-null", "in-values"],
)
def test_comparison_node_declares_slots_for_its_fields_in_order(node_class, slots):
    # when
    declared = node_class.__slots__
    # then
    assert declared == slots


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (Param(1), Param(1)),
        (Compare("eq", REF, Param(1)), Compare("eq", ColumnRef(Sheet, "count"), Param(1))),
        (Compare("lt", REF, OTHER), Compare("lt", REF, ColumnRef(Ledger, "count"))),
        (IsNull(REF, False), IsNull(ColumnRef(Sheet, "count"), False)),
        (InValues(REF, (Param(1), Param(2))), InValues(REF, (Param(1), Param(2)))),
        (InValues(REF, ()), InValues(ColumnRef(Sheet, "count"), ())),
    ],
    ids=["param", "compare-value", "compare-column", "is-null", "in-values", "in-no-values"],
)
def test_comparison_nodes_with_equal_fields_are_equal_with_equal_hash(left, right):
    # when
    same = (left == right, hash(left) == hash(right))
    # then
    assert same == (True, True)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (Param(1), Param(2)),
        (Compare("eq", REF, Param(1)), Compare("ne", REF, Param(1))),
        (Compare("eq", REF, Param(1)), Compare("eq", OTHER, Param(1))),
        (Compare("eq", REF, Param(1)), Compare("eq", REF, OTHER)),
        (IsNull(REF, False), IsNull(REF, True)),
        (InValues(REF, (Param(1), Param(2))), InValues(REF, (Param(2), Param(1)))),
    ],
    ids=["param", "op", "left", "right", "negated", "value-order"],
)
def test_comparison_nodes_with_other_fields_are_not_equal(left, right):
    # when
    equal = left == right
    # then
    assert not equal


@pytest.mark.parametrize(
    "node",
    [
        Param(1),
        Compare("eq", REF, Param(1)),
        IsNull(REF, False),
        InValues(REF, (Param(1),)),
    ],
    ids=["param", "compare", "is-null", "in-values"],
)
def test_comparison_node_is_frozen(node):
    # given
    name = dataclasses.fields(node)[0].name
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(node, name, None)


@pytest.mark.parametrize(
    "node",
    [
        Param([1]),
        Compare("eq", REF, Param([1])),
        InValues(REF, (Param([1]),)),
    ],
    ids=["param", "compare", "in-values"],
)
def test_comparison_node_holding_an_unhashable_value_raises_type_error_on_hash(node):
    # when / then
    with pytest.raises(TypeError):
        hash(node)


def test_compare_fields_are_op_then_left_then_right():
    # when
    node = Compare("ge", REF, Param(1))
    # then
    assert (node.op, node.left, node.right) == ("ge", REF, Param(1))


def test_is_null_fields_are_ref_then_negated():
    # when
    node = IsNull(REF, True)
    # then
    assert (node.ref, node.negated) == (REF, True)


def test_in_values_fields_are_ref_then_values():
    # when
    node = InValues(REF, (Param(2), Param(1)))
    # then
    assert (node.ref, node.values) == (REF, (Param(2), Param(1)))
