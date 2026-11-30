"""Laws of the type mapping (#9 part E1, ``platina.core.schema.mapping``).

``accepts(value_class(T), v)`` follows the documented rule for every declared type with a value
class and every kind of run-time value: ``ACCEPTED_KINDS`` (``tests/support/mapping.py``) is that
rule as data (no ``bool`` for a number, ``int`` promoted to ``float``, exactly ``date`` for
``date``, an aware ``datetime`` for ``datetime``, a member for an enum, an instance for a
``@value`` class). The law is exhaustive over the rows and the kinds (plain parametrize);
Hypothesis draws only the value of a kind: 3 examples per (row, kind) pair, since the pairs are
already exhaustive and each pair is a Hypothesis run of its own (its fixed cost dominates; 25
examples took ``make test-unit-ft`` from about 35 s to about 90 s, 3 keep it near 50 s).
``ACCEPTED_KINDS`` has a row for every declared type with a value class, so no row can be
forgotten. ``value_class`` and ``column_type`` read a declared type the same way however it is
spelled (``| None``, ``Annotated``, ``NewType``, a PEP 695 alias): every declared type of the
support module's groups crossed with every spelling. A type with no value class has no column
type, and one with a column type has a value class; the reverse fails only for a ``@value`` class
(value class, no column type) - pinned with the support module's groups. An enum with a member
value that is not a ``str`` has neither (an enum column stores its members' values as text,
maintainer 2026-12-01), and neither has a type with an unhashable member (``Literal[[1]] |
None``): both are in the unmapped group.
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from platina.core.schema.mapping import accepts, column_type, value_class
from tests.support.mapping import (
    ACCEPTED_KINDS,
    ALL_DECLARED,
    EMBEDDED,
    MAPPED,
    UNMAPPED,
    VALUE_KINDS,
    WRAPPERS,
    declared_id,
    declared_with_a_row,
    mapped_class,
    values_of,
    wrapped,
)


@pytest.mark.parametrize("kind", VALUE_KINDS)
@pytest.mark.parametrize(("declared", "accepted"), ACCEPTED_KINDS, ids=declared_id)
@settings(max_examples=3)  # rows x kinds are exhaustive: only the value within a kind varies
@given(data=st.data())
def test_mapping_law_accepts_follows_the_documented_rule(declared, accepted, kind, data):
    # given
    value = data.draw(values_of(kind))
    # when
    verdict = accepts(mapped_class(declared), value)
    # then
    assert verdict is (kind in accepted)


def test_mapping_law_every_declared_type_with_a_value_class_has_an_accepted_kinds_row():
    # when
    with_a_row = declared_with_a_row()
    # then
    assert with_a_row == set(MAPPED + EMBEDDED)


@pytest.mark.parametrize("wrapper", WRAPPERS)
@pytest.mark.parametrize("declared", ALL_DECLARED, ids=declared_id)
def test_mapping_law_value_class_ignores_the_spelling(declared, wrapper):
    # when
    cls = value_class(wrapped(declared, wrapper))
    # then
    assert cls is value_class(declared)


@pytest.mark.parametrize("wrapper", WRAPPERS)
@pytest.mark.parametrize("declared", ALL_DECLARED, ids=declared_id)
def test_mapping_law_column_type_ignores_the_spelling(declared, wrapper):
    # when
    found = column_type(wrapped(declared, wrapper))
    # then
    assert found == column_type(declared)


@pytest.mark.parametrize("declared", MAPPED, ids=declared_id)
def test_mapping_law_a_mapped_type_has_a_value_class_and_a_column_type(declared):
    # when
    both = (value_class(declared), column_type(declared))
    # then
    assert None not in both


@pytest.mark.parametrize("declared", UNMAPPED, ids=declared_id)
def test_mapping_law_an_unmapped_type_has_neither(declared):
    # when
    both = (value_class(declared), column_type(declared))
    # then
    assert both == (None, None)


@pytest.mark.parametrize("declared", EMBEDDED, ids=declared_id)
def test_mapping_law_a_value_class_has_a_value_class_but_no_column_type(declared):
    # when
    both = (value_class(declared), column_type(declared))
    # then
    assert both == (declared, None)
