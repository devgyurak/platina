"""``Expr``: the public operand marker that ``Column`` and ``Pred`` share (#9 part C1, spike 0011).

One covariant class with no members and no ``__eq__``; not exported from ``platina``. AST nodes
(``Node``) are never markers: that is pinned in ``test_nodes.py``. ``is_operand`` tells an
operand from a value, a node, a reference and an operation.
"""

import pytest

import platina
from platina import server_now
from platina.core.changes.types import build_op
from platina.core.expr.operand import Expr, is_operand
from platina.core.expr.refs import ColumnRef
from tests.support.entities import Order
from tests.support.operations import expr_operand


@pytest.mark.parametrize("kind", ["column", "path", "pred"])
def test_operand_of_each_kind_is_an_expr(kind):
    # when
    operand = expr_operand(kind)
    # then
    assert isinstance(operand, Expr)


@pytest.mark.parametrize("kind", ["column", "path", "pred"])
def test_is_operand_of_each_operand_kind_is_true(kind):
    # given
    operand = expr_operand(kind)
    # when
    result = is_operand(operand)
    # then
    assert result is True


@pytest.mark.parametrize(
    "candidate",
    [
        server_now(),
        ColumnRef(Order, "number"),
        build_op(ColumnRef(Order, "number"), "to", "A-2"),
        1,
        "x",
        None,
    ],
    ids=["node", "column-ref", "op", "int", "str", "none"],
)
def test_is_operand_of_a_non_operand_is_false(candidate):
    # when
    result = is_operand(candidate)
    # then
    assert result is False


def test_expr_declares_empty_slots():
    # when
    slots = Expr.__slots__
    # then
    assert slots == ()


def test_expr_defines_no_equality_of_its_own():
    # when
    members = vars(Expr)
    # then
    assert "__eq__" not in members


def test_expr_is_not_exported_from_platina():
    # when
    exported = vars(platina)
    # then
    assert "Expr" not in exported
