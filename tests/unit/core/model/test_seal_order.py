"""Seal reports the first violation in a fixed order (#9 part E2).

For each entity in registry order: its annotations (F2), then each column field in declaration
order, then each relation in declaration order; then each value; then each event; then the
checks across classes (F8, O1-O8). A declaration with several mistakes is reported at the first
one in that order, whatever the order of the source.

E3 (maintainer, 2026-12-01): for each entity, after its relations, its indexes (in
``Meta.indexes`` order), then its checks (in ``Meta.checks`` order), then its ``@invariant``
methods (in class-body order) - all before the next entity, so before values and events. A second
identical index is reported before any check's lambda runs.
"""

import pytest

from platina import SealError
from tests.support import constraints
from tests.support.constraints import checks, indexes, invariant_method, meta
from tests.support.seal import (
    LATE_ENTITY,
    LATE_VALUE,
    NOTE,
    NULLABLE_SHIPPED,
    build_module,
    event_module,
    line_of,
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


# --------------------------------------------------------------------------- constraints (E3)


def test_seal_checks_relations_before_indexes():
    # given: a broken index and a broken relation declared after it
    module = constraints.thing_module(
        meta(indexes("()")),
        "notes: Rel[list[Note]] = one_to_many(lambda: Note.position)",
        after=NOTE,
    )
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.field == "notes"


def test_seal_checks_indexes_before_checks():
    # given: Meta lists the broken checks before the broken indexes
    source = constraints.thing_source(meta(checks("Thing.b"), indexes("Thing.a")))
    module = build_module(source)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location.line == line_of(source, "lambda: Thing.a")  # type: ignore[union-attr]


def test_seal_reports_a_repeated_index_before_a_check_whose_lambda_raises():
    # given: Meta lists the raising check before the repeated index
    module = constraints.thing_module(
        meta(checks("Missing.a >= 0"), indexes("(Thing.a,)", "(Thing.a,)"))
    )
    # when / then
    with pytest.raises(SealError, match="the same index twice"):
        seal_modules(module)


def test_seal_checks_checks_before_invariants():
    # given: the broken invariant is defined before Meta
    source = constraints.thing_source(invariant_method("rule", "()"), meta(checks("Thing.b")))
    module = build_module(source)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.field is None


def test_seal_checks_indexes_in_meta_order():
    # given
    source = constraints.thing_source(meta(indexes("Thing.b", "(User.name,)")))
    module = build_module(source)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location.line == line_of(source, "lambda: Thing.b")  # type: ignore[union-attr]


def test_seal_checks_checks_in_meta_order():
    # given
    source = constraints.thing_source(meta(checks("Thing.b", "User.name == 'x'")))
    module = build_module(source)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location.line == line_of(source, "lambda: Thing.b")  # type: ignore[union-attr]


def test_seal_checks_invariants_in_class_body_order():
    # given: zeta is defined before alpha, and both are broken
    module = constraints.thing_module(
        invariant_method("zeta", "()"), invariant_method("alpha", "()")
    )
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.field == "zeta"


def test_seal_checks_an_entitys_constraints_before_the_next_entity():
    # given: Thing has a broken index, and Late, collected after it, a field with no column type
    module = constraints.thing_module(meta(indexes("()")), after=LATE_ENTITY)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.entity is module.Thing


def test_seal_checks_an_earlier_entitys_columns_before_a_later_entitys_constraints():
    # given: Root, collected before Thing, has a field with no column type
    module = constraints.thing_module(meta(indexes("()")), root=["x: Col[object]"])
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Root, "x")


def test_seal_checks_entity_constraints_before_values():
    # given: Thing has a broken index, and the value Late a field with no column type
    module = constraints.thing_module(meta(indexes("()")), after=LATE_VALUE)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.entity is module.Thing
