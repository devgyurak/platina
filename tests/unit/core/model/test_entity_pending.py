"""The ``Entity`` methods that are declared but not delivered yet (ADR-0003, maintainer 2026-11-30).

``ref``, ``where``, ``stub``, ``set`` and ``delete`` have their final signatures from #9, so a
field with a reserved name is a type error; each raises ``NotImplementedError`` naming the issue
that delivers it. Reading a relation on an instance (#9 part C2) is pending the same way, under the
key ``"relation read"``, until #11 loads relations. The literal map below is the gate: a delivery
that implements one of them must shrink it.
"""

import pytest

from tests.support.entities import pending_entity_methods, pending_message
from tests.support.relations import pending_relation_reads


def test_entity_methods_and_reads_still_pending_are_exactly_these():
    # when
    pending = pending_entity_methods() | pending_relation_reads()
    # then
    assert pending == {
        "ref": "#11",
        "stub": "#11",
        "set": "#13",
        "delete": "#13",
        "where": "#83",
        "relation read": "#11",
    }


@pytest.mark.parametrize(
    ("name", "issue"),
    [("ref", "#11"), ("stub", "#11"), ("set", "#13"), ("delete", "#13"), ("where", "#83")],
)
def test_entity_pending_method_message_names_the_method_and_the_issue(name, issue):
    # when
    message = pending_message(name)
    # then
    assert message == f"Order.{name} is not implemented yet; it arrives with {issue}"
