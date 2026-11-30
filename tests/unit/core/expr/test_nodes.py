"""``Expr`` and ``server_now()``: the operand marker and the server-clock node (#9 part B1).

``server_now()`` builds a node for the database to evaluate; it reads no clock itself (the core
does no I/O, guard A105).
"""

import dataclasses

import pytest

from platina.core.expr.nodes import Expr, server_now


def test_server_now_returns_an_expr():
    # when
    node = server_now()
    # then
    assert isinstance(node, Expr)


def test_server_now_node_is_frozen():
    # given
    node = server_now()
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(node, "at", 0)  # noqa: B010 - an attribute the node does not declare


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
