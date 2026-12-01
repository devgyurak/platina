"""The sealed entity map's records (``platina.core.schema.entities``, #9 part E2).

``ColumnInfo``, ``RelationInfo``, ``EntityInfo``, ``EventInfo`` and ``EntityMap`` are frozen,
slotted dataclasses holding classes as plain ``type`` objects. ``EntityMap.entity(cls)`` and
``.event(cls)`` return the record of ``cls``, and a ``KeyError`` for a class not in the map.
``EntityInfo.column(*path)`` returns the column at a field path (two names for an embedded part)
and ``.relation(name)`` the relation of that name, each a ``KeyError`` when there is none.
"""

import pytest

from tests.support.entity_map import (
    EMPTY,
    ENTITY,
    EVENT,
    KEY,
    PART,
    RELATION,
    SAMPLE_MAP,
    Sample,
)
from tests.support.fields import rejects_new_attribute


@pytest.mark.parametrize(
    ("record", "name"),
    [
        (KEY, "name"),
        (KEY, "other"),
        (RELATION, "target"),
        (ENTITY, "table"),
        (EVENT, "aggregate"),
        (SAMPLE_MAP, "entities"),
        (SAMPLE_MAP, "other"),
    ],
    ids=["column-field", "column-new", "relation", "entity", "event", "map-field", "map-new"],
)
def test_entity_map_record_is_immutable(record, name):
    # when
    rejected = rejects_new_attribute(record, name)
    # then
    assert rejected


def test_entity_map_entity_returns_the_record_of_the_class():
    # when
    info = SAMPLE_MAP.entity(Sample)
    # then
    assert info is ENTITY


def test_entity_map_event_returns_the_record_of_the_class():
    # when
    info = SAMPLE_MAP.event(Sample)
    # then
    assert info is EVENT


def test_entity_map_entity_of_a_class_not_in_it_raises_key_error():
    # when / then
    with pytest.raises(KeyError):
        EMPTY.entity(Sample)


def test_entity_map_event_of_a_class_not_in_it_raises_key_error():
    # when / then
    with pytest.raises(KeyError):
        EMPTY.event(Sample)


@pytest.mark.parametrize(
    ("path", "expected"),
    [(("id",), KEY), (("total", "amount"), PART)],
    ids=["field", "embedded-part"],
)
def test_entity_info_column_returns_the_column_at_the_field_path(path, expected):
    # when
    column = ENTITY.column(*path)
    # then
    assert column is expected


@pytest.mark.parametrize(
    "path",
    [("missing",), ("total",), ("total_amount",), ("amount",), ("total", "amount", "x")],
    ids=["unknown", "whole-embedded-field", "sql-name", "part-alone", "too-long"],
)
def test_entity_info_column_of_no_field_path_raises_key_error(path):
    # when / then
    with pytest.raises(KeyError):
        ENTITY.column(*path)


def test_entity_info_relation_returns_the_relation_of_the_name():
    # when
    relation = ENTITY.relation("parent")
    # then
    assert relation is RELATION


@pytest.mark.parametrize(
    "name", ["missing", "parent_id", "id"], ids=["unknown", "its-key", "a-column"]
)
def test_entity_info_relation_of_no_relation_name_raises_key_error(name):
    # when / then
    with pytest.raises(KeyError):
        ENTITY.relation(name)
