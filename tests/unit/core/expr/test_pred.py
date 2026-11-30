"""``Pred[O]``: a predicate as data over one AST node (#9 part D).

A frozen, slotted dataclass with one field, ``node``, built by the core's ``build_pred`` (the
comparison operators call it); ``Pred()`` / ``Pred(x)`` raise ``TypeError`` and are type errors
(the checkers see ``__init__(self, never: Never, /)``). Equality and hash are structural over the
node, so a node holding an unhashable value makes ``hash()`` raise ``TypeError``. A predicate has
no truth value: ``bool``, ``if``, ``and``, ``not`` and a chained comparison raise ``UsageError``.
A pickle round trip gives an equal predicate. ``UseIsNull`` only types ``col == None``: it is no
operand and no node. Neither is exported from ``platina``.
"""

import dataclasses
import operator
import pickle
from decimal import Decimal

import pytest

import platina
from platina import UsageError
from platina.core.expr.nodes import Compare, Node, Param
from platina.core.expr.operand import Expr
from platina.core.expr.pred import Pred, UseIsNull, build_pred
from platina.core.expr.refs import ColumnRef
from tests.support.comparisons import (
    Sheet,
    chained,
    sample_predicate,
    truth_by_and,
    truth_by_if,
    truth_by_not,
    truth_by_or,
)
from tests.support.operations import untyped

REF = ColumnRef(Sheet, "count")


def test_pred_called_without_arguments_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        untyped(Pred)()


def test_pred_called_with_a_node_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        untyped(Pred)(Compare("eq", REF, Param(1)))


def test_build_pred_returns_a_pred_holding_the_node():
    # given
    node = Compare("eq", REF, Param(1))
    # when
    pred = build_pred(node)
    # then
    assert (type(pred), pred.node) == (Pred, node)


def test_pred_is_an_operand_marker():
    # when
    derived = issubclass(Pred, Expr)
    # then
    assert derived


def test_pred_has_one_dataclass_field_named_node():
    # when
    names = tuple(map(operator.attrgetter("name"), dataclasses.fields(untyped(Pred))))
    # then
    assert names == ("node",)


def test_pred_declares_a_slot_for_its_node():
    # when
    slots = Pred.__slots__
    # then
    assert slots == ("node",)


def test_pred_is_frozen():
    # given
    pred = build_pred(Compare("eq", REF, Param(1)))
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        pred.node = Compare("eq", REF, Param(2))  # type: ignore[misc]


def test_pred_over_equal_nodes_is_equal():
    # when
    left = build_pred(Compare("eq", REF, Param(1)))
    right = build_pred(Compare("eq", ColumnRef(Sheet, "count"), Param(1)))
    # then
    assert left == right


def test_pred_over_equal_nodes_has_equal_hash():
    # when
    left = build_pred(Compare("eq", REF, Param(1)))
    right = build_pred(Compare("eq", ColumnRef(Sheet, "count"), Param(1)))
    # then
    assert hash(left) == hash(right)


def test_pred_over_other_nodes_is_not_equal():
    # given
    pred = build_pred(Compare("eq", REF, Param(1)))
    # when
    other = build_pred(Compare("ne", REF, Param(1)))
    # then
    assert pred != other


def test_pred_over_a_node_holding_an_unhashable_value_raises_type_error_on_hash():
    # given
    pred = build_pred(Compare("eq", REF, Param([1, 2])))
    # when / then
    with pytest.raises(TypeError):
        hash(pred)


@pytest.mark.parametrize(
    "use",
    [
        bool,
        truth_by_if,
        truth_by_not,
        lambda pred: truth_by_and(pred, pred),
        lambda pred: truth_by_or(pred, pred),
    ],
    ids=["bool", "if", "not", "and", "or"],
)
def test_pred_truth_value_raises_usage_error(use):
    # given
    pred = build_pred(Compare("eq", REF, Param(1)))
    # when / then
    with pytest.raises(UsageError):
        use(pred)


def test_pred_chained_comparison_raises_usage_error():
    """``Decimal(0) < Sheet.amount < Decimal(10)`` takes the truth value of the first predicate."""
    # when / then
    with pytest.raises(UsageError):
        chained(Decimal(0), Sheet.amount, Decimal(10))


@pytest.mark.parametrize("kind", ["value", "column", "path", "is-null", "in"])
def test_pred_pickle_round_trip_is_equal(kind):
    # given
    pred = sample_predicate(kind)
    # when
    restored = pickle.loads(pickle.dumps(pred))
    # then
    assert restored == pred


@pytest.mark.parametrize("name", ["Pred", "UseIsNull", "build_pred"])
def test_predicate_names_are_not_exported_from_platina(name):
    # when
    exported = vars(platina)
    # then
    assert name not in exported


@pytest.mark.parametrize("base", [Expr, Node], ids=["operand", "node"])
def test_use_is_null_is_neither_an_operand_nor_a_node(base):
    # when
    derived = issubclass(UseIsNull, base)
    # then
    assert not derived


def test_use_is_null_called_with_an_argument_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        untyped(UseIsNull)(None)
