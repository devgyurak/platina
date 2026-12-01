"""The sealed map's records of indexes, checks and invariants (``platina.core.schema.entities``,
#9 part E3).

``IndexInfo(terms)`` of ``IndexTerm(path, descending)``, ``CheckInfo(node)`` and
``InvariantInfo(name, fields)`` are frozen metadata like the E2 records; ``EntityInfo`` gains
``indexes``, ``checks`` and ``invariants``, each defaulting to ``()``.
"""

import pytest

from platina.core.expr.nodes import Compare, Param
from platina.core.expr.refs import ColumnRef
from platina.core.schema.entities import CheckInfo, IndexInfo, IndexTerm, InvariantInfo
from tests.support.entity_map import ENTITY, Sample
from tests.support.fields import rejects_new_attribute

TERM = IndexTerm(path=("total", "amount"), descending=True)
INDEX = IndexInfo(terms=(TERM,))
CHECK = CheckInfo(node=Compare("ge", ColumnRef(Sample, "count"), Param(0)))
INVARIANT = InvariantInfo(name="rule", fields=(("total",), ("count",)))


def test_entity_info_without_constraints_has_none():
    # when
    found = (ENTITY.indexes, ENTITY.checks, ENTITY.invariants)
    # then
    assert found == ((), (), ())


@pytest.mark.parametrize(
    ("record", "name"),
    [
        (TERM, "descending"),
        (TERM, "other"),
        (INDEX, "terms"),
        (CHECK, "node"),
        (INVARIANT, "fields"),
        (INVARIANT, "other"),
    ],
    ids=["term-field", "term-new", "index", "check", "invariant-field", "invariant-new"],
)
def test_constraint_record_is_immutable(record, name):
    # when
    rejected = rejects_new_attribute(record, name)
    # then
    assert rejected


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (IndexTerm(("a",), True), IndexTerm(("a",), True)),
        (IndexInfo((IndexTerm(("a",), False),)), IndexInfo((IndexTerm(("a",), False),))),
        (
            CheckInfo(Compare("ge", ColumnRef(Sample, "count"), Param(0))),
            CheckInfo(Compare("ge", ColumnRef(Sample, "count"), Param(0))),
        ),
        (InvariantInfo("rule", (("a",),)), InvariantInfo("rule", (("a",),))),
    ],
    ids=["term", "index", "check", "invariant"],
)
def test_constraint_records_of_equal_fields_are_equal(left, right):
    # when
    equal = left == right
    # then
    assert equal
