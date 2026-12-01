"""Seal reports the first violation in a fixed order (#9 part E2).

For each entity in registry order: its annotations (F2), then each column field in declaration
order, then each relation in declaration order; then each value; then each event; then the
checks across classes (F8, O1-O8). A declaration with several mistakes is reported at the first
one in that order, whatever the order of the source.
"""

import pytest

from platina import SealError
from tests.support.seal import (
    LATE_ENTITY,
    LATE_VALUE,
    NOTE,
    NULLABLE_SHIPPED,
    event_module,
    seal_modules,
    thing_module,
    value_module,
)


def test_seal_reports_the_first_column_field_in_declaration_order():
    # given
    module = thing_module("a: Col[object]", "b: Col[int] = column(length=3)")
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.field == "a"


def test_seal_checks_column_fields_before_relations():
    # given: the broken relation is declared before the broken column
    module = thing_module(
        "notes: Rel[list[Note]] = one_to_many(lambda: Note.position)",
        "x: Col[object]",
        after=NOTE,
    )
    # when / then
    with pytest.raises(SealError, match="has no column type") as raised:
        seal_modules(module)
    assert raised.value.field == "x"


def test_seal_checks_entities_in_registry_order():
    # given: Root is collected before Thing, and both are broken
    module = thing_module("y: Col[object]", root=["x: Col[object]"])
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Root, "x")


def test_seal_checks_entities_before_values():
    # given: the broken value Extra is defined before the broken entity Late
    module = value_module("x: Col[object]", after=LATE_ENTITY)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.entity is module.Late


def test_seal_checks_values_before_events():
    # given: the broken event Shipped is defined before the broken value Late
    module = event_module("Shipped.root_id", "root_id: Col[Id[Root] | None]", after=LATE_VALUE)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.entity is module.Late


def test_seal_checks_events_before_names_across_classes():
    # given: Thing reuses User's table, and Shipped's aggregate column is nullable
    module = thing_module(table="users", after=NULLABLE_SHIPPED)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.entity is module.Shipped


def test_seal_checks_each_class_before_names_across_classes():
    # given: Thing reuses User's table and has a field with no column type
    module = thing_module("x: Col[object]", table="users")
    # when / then
    with pytest.raises(SealError, match="has no column type") as raised:
        seal_modules(module)
    assert raised.value.field == "x"
