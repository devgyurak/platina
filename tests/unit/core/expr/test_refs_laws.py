"""Laws of ``ColumnRef`` equality and hash over nested references (#9 part C1), and of
``RelationRef``'s (part C2).

A path column's reference nests one ``ColumnRef`` in another (``ColumnRef(Order, "total",
ColumnRef(Money, "amount"))``); AST nodes and operations compare and hash by it, so equality must
be structural at every level. The strategy (``tests/support/strategies.py``) draws few owners and
names, so equal references built from different objects are common; ``relation_refs()``
(``tests/support/relations.py``) does the same for relation references.
"""

from hypothesis import given

from platina.core.expr.refs import ColumnRef
from tests.support.operations import rebuilt
from tests.support.relations import column_ref_like, rebuilt_relation_ref, relation_refs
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


@given(relation_refs(), relation_refs())
def test_relation_ref_law_equal_refs_have_equal_hashes(a, b):
    # when
    equal = a == b
    # then
    assert not equal or hash(a) == hash(b)


@given(relation_refs(), relation_refs())
def test_relation_ref_law_equality_is_symmetric(a, b):
    # when
    forward, backward = a == b, b == a
    # then
    assert forward is backward


@given(relation_refs(), relation_refs())
def test_relation_ref_law_equal_exactly_when_owner_and_name_are(a, b):
    # when
    equal = a == b
    # then
    assert equal is (a.owner is b.owner and a.name == b.name)


@given(relation_refs())
def test_relation_ref_law_a_structural_copy_is_equal_with_the_same_hash(a):
    # when
    copy = rebuilt_relation_ref(a)
    # then
    assert copy is not a
    assert (copy == a, hash(copy)) == (True, hash(a))


@given(relation_refs())
def test_relation_ref_law_never_equals_the_column_ref_of_the_same_field(a):
    # when
    equal = a == column_ref_like(a)
    # then
    assert equal is False
