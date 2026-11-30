"""``Node`` and ``server_now()``: the AST base and the server-clock node (#9 parts B1 and C1).

``server_now()`` builds a node for the database to evaluate; it reads no clock itself (the core
does no I/O, guard A105). The AST base is ``Node`` (renamed from ``nodes.Expr`` in C1); the public
operand marker ``Expr`` lives in ``platina.core.expr.operand`` and no AST node is one.
"""

from platina.core.expr import nodes
from platina.core.expr.nodes import Node, server_now
from platina.core.expr.operand import Expr
from tests.support.fields import rejects_new_attribute


def test_server_now_returns_a_node():
    # when
    node = server_now()
    # then
    assert isinstance(node, Node)


def test_server_now_node_is_not_an_operand_marker():
    # when
    node = server_now()
    # then
    assert not isinstance(node, Expr)


def test_nodes_module_no_longer_defines_expr():
    # when
    names = vars(nodes)
    # then
    assert "Expr" not in names


def test_server_now_node_rejects_an_undeclared_attribute():
    # given
    node = server_now()
    # when
    rejected = rejects_new_attribute(node, "at")
    # then
    assert rejected


def test_server_now_nodes_are_equal():
    # when
    left, right = server_now(), server_now()
    # then
    assert left == right


def test_server_now_nodes_have_equal_hashes():
    # when
    left, right = server_now(), server_now()
    # then
    assert hash(left) == hash(right)
