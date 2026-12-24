"""The boolean and aggregate nodes and ``conjunction`` (#10)."""

import dataclasses

import pytest

from platina.core.expr.nodes import Aggregate, And, CountAll, IsNull, Node, Not, Or, conjunction
from platina.core.expr.refs import ColumnRef
from tests.support.comparisons import Sheet

A = IsNull(ColumnRef(Sheet, "note"), False)
B = IsNull(ColumnRef(Sheet, "note"), True)
C = IsNull(ColumnRef(Sheet, "count"), False)


@pytest.mark.parametrize(
    ("node", "field"),
    [
        (And((A,)), "parts"),
        (Or((A,)), "parts"),
        (Not(A), "part"),
        (Aggregate("count", A.ref), "ref"),
    ],
    ids=["and", "or", "not", "aggregate"],
)
def test_boolean_and_aggregate_nodes_are_frozen_nodes(node, field):
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(node, field, A)
    assert isinstance(node, Node)


@pytest.mark.parametrize(
    "node",
    [And((A,)), Or((A,)), Not(A), Aggregate("count", A.ref), CountAll()],
    ids=["and", "or", "not", "aggregate", "count-all"],
)
def test_boolean_and_aggregate_nodes_have_slots(node):
    # when
    has_dict = hasattr(node, "__dict__")
    # then
    assert not has_dict


def test_and_and_or_of_the_same_parts_are_different():
    # when
    both, either = And((A, B)), Or((A, B))
    # then
    assert both != either


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        ((), And(())),
        ((A,), A),
        ((A, B), And((A, B))),
        ((B, A), And((B, A))),
        ((And((A, B)), C), And((A, B, C))),
        ((And(()), C), C),
        ((And((And((A, B)), C)),), And((A, B, C))),
        ((A, And((And(()),))), A),
        ((Or((A, B)), C), And((Or((A, B)), C))),
    ],
    ids=[
        "none",
        "one",
        "two",
        "order-kept",
        "nested-and",
        "empty-and",
        "two-levels",
        "empty-inside",
        "or-kept",
    ],
)
def test_conjunction_combines_predicates_with_and(parts, expected):
    # when
    node = conjunction(parts)
    # then
    assert node == expected
