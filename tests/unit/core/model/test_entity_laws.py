"""Laws of entity equality and hash over generated entities (#54, ADR-0003 Decision 4).

The strategies (``tests/support/strategies.py``) draw few keys and values, so equal entities are
common, and cover columns without a value (``version``, a server default, a parent key, an
``identity`` key). Only entities with a ``uuid7`` key are hashed: a new ``identity``-key entity
has no hash.
"""

from hypothesis import given

from tests.support.strategies import entities, entities_and_others, uuid7_entities


@given(uuid7_entities(), uuid7_entities())
def test_entity_law_equal_entities_have_equal_hashes(a, b):
    # when
    equal = a == b
    # then
    assert not equal or hash(a) == hash(b)


@given(entities())
def test_entity_law_equality_is_reflexive(a):
    # when
    equal = a == a
    # then
    assert equal is True


@given(entities(), entities())
def test_entity_law_equality_is_symmetric(a, b):
    # when
    forward, backward = a == b, b == a
    # then
    assert forward is backward


@given(entities_and_others(), entities_and_others())
def test_entity_law_equality_never_raises_and_returns_a_bool(a, b):
    # when
    result = a == b
    # then
    assert isinstance(result, bool)
