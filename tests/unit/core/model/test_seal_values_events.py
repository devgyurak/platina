"""Seal's checks of ``@value`` and ``@event`` classes (#9 part E2: F1, F5, F6 on values; V1).

A value's fields become columns when it is embedded, so each is checked as a column even when no
entity embeds it: no column type (F1), ``length`` / ``enum_as`` on another type (F6), and a
field whose type is a ``@value`` - "a value inside a value" (F5, decision 6).

An event's ``aggregate=`` lambda (V1, decision 7) returns a column of the event class itself,
whose declared type is non-null ``Id[R]`` with ``R`` an entity of the registry declared
``aggregate_root=True``. An aggregate column of an identity-keyed root (``Col[int]``) is a
``SealError`` in Phase 1a, and so is ``Col[Id[R]]`` of a root whose key is ``identity``. Every
other event field's type, ``| None`` allowed, is a type of the type mapping or a ``@value`` class
(maintainer, 2026-12-01); any other - an entity, ``bytes``, ``list[str]``, a plain class, an enum
whose values are not all ``str``, ``object``, ``time`` - is "an event field is a type of the type
mapping or a @value class", with the mapping's hint. ``E`` of an ``Id[E]`` field of a value or an
event is an entity class (a ``@value``, an ``@event`` or ``int`` is "not an entity class"). Each
error names the declaring class (``entity``) and, where the rule is about one of its fields, the
field.
"""

import pytest

from platina import SealError
from tests.support.mapping import GENERIC_HINT, NON_TEXT_ENUM_HINT
from tests.support.seal import (
    LOGGED,
    entity_classes,
    event_module,
    seal_modules,
    value_module,
)

ID_OF_NO_ENTITY = pytest.mark.parametrize(
    ("line", "after", "shown"),
    [
        ("x: Col[Id[Money]]", "", "Money"),
        ("x: Col[Id[Logged]]", LOGGED, "Logged"),
        ("x: Col[Id[int]]", "", "int"),
    ],
    ids=["registered-value", "registered-event", "int"],
)

# --------------------------------------------------------------------------- values


@pytest.mark.parametrize(
    "line",
    ["x: Col[object]", "x: Col[time]", "x: Col[Level]", 'x: Col[Literal["a"]]'],
    ids=["object", "time", "int-enum", "literal"],
)
def test_seal_value_field_without_a_column_type_raises_seal_error(line):
    # given
    module = value_module(line)
    # when / then
    with pytest.raises(SealError, match="has no column type") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Extra, "x")


@pytest.mark.parametrize(
    ("line", "option"),
    [
        ("x: Col[int] = column(length=5)", "length"),
        ('x: Col[str] = column(enum_as="text")', "enum_as"),
    ],
    ids=["length-on-int", "enum-as-on-str"],
)
def test_seal_value_field_option_for_another_type_raises_seal_error(line, option):
    # given
    module = value_module(line)
    # when / then
    with pytest.raises(SealError, match=option) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Extra, "x")


@pytest.mark.parametrize(
    "line",
    ["inner: Col[Money]", "inner: Col[Money | None] = column(default=None)"],
    ids=["value", "nullable-value"],
)
def test_seal_value_inside_a_value_raises_seal_error(line):
    # given
    module = value_module(line)
    # when / then
    with pytest.raises(SealError, match="a value inside a value") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Extra, "inner")


def test_seal_value_of_mapped_fields_seals_without_an_entity_embedding_it():
    # given
    module = value_module("x: Col[str] = column(length=5)", "y: Col[Status]")
    # when
    sealed = seal_modules(module)
    # then
    assert entity_classes(sealed) == (module.User, module.Counter, module.Root)


@ID_OF_NO_ENTITY
def test_seal_value_field_id_of_a_class_that_is_no_entity_raises_seal_error(line, after, shown):
    # given
    module = value_module(line, after=after)
    # when / then
    with pytest.raises(
        SealError, match=rf"Extra\.x is declared with Id\[{shown}\], but {shown} is not an entity"
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Extra, "x")


# --------------------------------------------------------------------------- events (V1)


def test_seal_event_of_an_aggregate_root_maps_to_the_root_and_its_field():
    # given
    module = event_module("Shipped.root_id", "root_id: Col[Id[Root]]", "note: Col[str]")
    # when
    info = seal_modules(module).event(module.Shipped)
    # then
    assert (info.cls, info.aggregate, info.aggregate_field) == (
        module.Shipped,
        module.Root,
        "root_id",
    )


@pytest.mark.parametrize(
    "aggregate",
    ["Root.id", "Root", "42", "Shipped"],
    ids=["column-of-another-class", "entity-class", "not-a-column", "the-event-class"],
)
def test_seal_event_aggregate_that_is_not_a_column_of_the_event_raises_seal_error(aggregate):
    # given
    module = event_module(aggregate, "root_id: Col[Id[Root]]")
    # when / then
    with pytest.raises(SealError, match="Shipped") as raised:
        seal_modules(module)
    assert raised.value.entity is module.Shipped


@pytest.mark.parametrize(
    "line",
    [
        "root_id: Col[Id[Root] | None]",
        "root_id: Col[UUID]",
        "root_id: Col[str]",
        "root_id: Col[Id[User]]",
        "root_id: Col[Id[Money]]",
    ],
    ids=["nullable", "plain-uuid", "str", "entity-not-a-root", "not-an-entity"],
)
def test_seal_event_aggregate_column_not_a_root_key_raises_seal_error_naming_it(line):
    # given
    module = event_module("Shipped.root_id", line)
    # when / then
    with pytest.raises(SealError, match="Shipped") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Shipped, "root_id")


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ("tally_id: Col[int]", "tally_id"),
        ("tally_id: Col[Id[Tally]]", "tally_id"),
        ("counter_id: Col[Id[Counter]]", "counter_id"),
    ],
    ids=["int", "id-of-an-identity-root", "id-of-an-identity-entity"],
)
def test_seal_event_aggregate_column_of_an_identity_key_raises_seal_error_in_phase_1a(line, field):
    # given: Tally is an aggregate root with an identity key, Counter an entity with one
    module = event_module(f"Shipped.{field}", line)
    # when / then
    with pytest.raises(SealError, match="identity-key root is not supported") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Shipped, field)


@ID_OF_NO_ENTITY
def test_seal_event_field_id_of_a_class_that_is_no_entity_raises_seal_error(line, after, shown):
    # given
    module = event_module("Shipped.root_id", "root_id: Col[Id[Root]]", line, after=after)
    # when / then
    with pytest.raises(
        SealError,
        match=rf"Shipped\.x is declared with Id\[{shown}\], but {shown} is not an entity",
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Shipped, "x")


@pytest.mark.parametrize(
    "line",
    [
        "x: Col[User]",
        "x: Col[bytes]",
        "x: Col[list[str]]",
        "x: Col[Helper]",
        "x: Col[Level]",
        "x: Col[object]",
        "x: Col[time]",
    ],
    ids=["entity", "bytes", "list", "plain-class", "int-enum", "object", "time"],
)
def test_seal_event_field_of_neither_a_mapped_type_nor_a_value_raises_seal_error(line):
    # given
    module = event_module("Shipped.root_id", "root_id: Col[Id[Root]]", line)
    # when / then
    with pytest.raises(
        SealError, match="an event field is a type of the type mapping or a @value class"
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Shipped, "x")


@pytest.mark.parametrize(
    ("line", "hint"),
    [
        ("x: Col[User]", GENERIC_HINT),
        ("x: Col[bytes]", GENERIC_HINT),
        ("x: Col[Level]", NON_TEXT_ENUM_HINT),
    ],
    ids=["entity", "bytes", "int-enum"],
)
def test_seal_event_field_of_neither_a_mapped_type_nor_a_value_hint_is_the_mappings(line, hint):
    # given
    module = event_module("Shipped.root_id", "root_id: Col[Id[Root]]", line)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.hint == hint


@pytest.mark.parametrize(
    "line",
    [
        "note: Col[str]",
        "note: Col[str | None]",
        "status: Col[Status]",
        "total: Col[Money]",
        "total: Col[Money | None]",
    ],
    ids=["mapped", "nullable-mapped", "str-enum", "value", "nullable-value"],
)
def test_seal_event_field_of_a_mapped_type_or_a_value_seals(line):
    # given
    module = event_module("Shipped.root_id", "root_id: Col[Id[Root]]", line)
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.event(module.Shipped).aggregate is module.Root


def test_seal_ordered_event_of_a_root_without_a_version_raises_seal_error():
    # given
    module = event_module(
        "Shipped.late_id",
        "late_id: Col[Id[Late]]",
        after="\n\nclass Late(Entity, table='lates', aggregate_root=True):\n"
        "    id: Col[Id[Late]] = pk()\n",
    )
    # when / then
    with pytest.raises(SealError, match="Late has no version_column") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Shipped, "late_id")
    assert "ordered=False" in str(raised.value.hint)
