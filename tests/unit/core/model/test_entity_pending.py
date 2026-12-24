"""The ``Entity`` methods that are declared but not delivered yet (ADR-0003, maintainer 2026-11-30).

``where``, ``set`` and ``delete`` have their final signatures from #9, so a field with a reserved
name is a type error; each raises ``NotImplementedError`` naming the issue that delivers it. The
literal map below is the gate: a delivery that implements one of them must shrink it (#11 delivered
``ref``, ``stub`` and the read of a relation).
"""

import pytest

from tests.support.entities import pending_entity_methods, pending_message


def test_entity_methods_still_pending_are_exactly_these():
    # when
    pending = pending_entity_methods()
    # then
    assert pending == {
        "set": "#13",
        "delete": "#13",
        "where": "#83",
    }


@pytest.mark.parametrize(
    ("name", "issue"),
    [("set", "#13"), ("delete", "#13"), ("where", "#83")],
)
def test_entity_pending_method_message_names_the_method_and_the_issue(name, issue):
    # when
    message = pending_message(name)
    # then
    assert message == f"Order.{name} is not implemented yet; it arrives with {issue}"
