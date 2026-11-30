"""Laws of ``ColumnRef`` equality and hash over nested references (#9 part C1).

A path column's reference nests one ``ColumnRef`` in another (``ColumnRef(Order, "total",
ColumnRef(Money, "amount"))``); AST nodes and operations compare and hash by it, so equality must
be structural at every level. The strategy (``tests/support/strategies.py``) draws few owners and
names, so equal references built from different objects are common.
"""

from hypothesis import given

from platina.core.expr.refs import ColumnRef
from tests.support.operations import rebuilt
from tests.support.strategies import column_refs


@given(column_refs(), column_refs())
def test_column_ref_law_equal_refs_have_equal_hashes(a, b):
    # when
    equal = a == b
    # then
    assert not equal or hash(a) == hash(b)


@given(column_refs())
def test_column_ref_law_equality_is_reflexive(a):
    # when
    equal = a == a
    # then
    assert equal is True


@given(column_refs(), column_refs())
def test_column_ref_law_equality_is_symmetric(a, b):
    # when
    forward, backward = a == b, b == a
    # then
    assert forward is backward


@given(column_refs())
def test_column_ref_law_a_structural_copy_is_equal(a):
    # when
    copy = rebuilt(a)
    # then
    assert copy is not a
    assert copy == a


@given(column_refs())
def test_column_ref_law_a_structural_copy_has_the_same_hash(a):
    # when
    copy = rebuilt(a)
    # then
    assert hash(copy) == hash(a)


@given(column_refs(), column_refs())
def test_column_ref_law_equal_owner_and_name_are_equal_only_with_equal_parts(a, part):
    # given
    with_part = ColumnRef(a.owner, a.name, part)
    # when
    equal = with_part == ColumnRef(a.owner, a.name, a.part)
    # then
    assert equal is (part == a.part)
