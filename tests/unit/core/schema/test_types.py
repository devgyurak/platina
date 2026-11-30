"""``Id[E]``, ``is_value_class`` and ``is_entity_class`` in the frozen schema layer (#9 parts B1, C1)."""

from typing import get_origin
from uuid import UUID

import pytest

from platina import Entity
from platina.core.schema.types import Id, is_entity_class, is_value_class
from tests.support import entities
from tests.support.fields import Money, Order, Plain


def test_id_is_a_uuid_subclass():
    # when
    subclass = issubclass(Id, UUID)
    # then
    assert subclass


def test_id_subscripted_by_an_entity_has_origin_id():
    # when
    alias = Id[Order]
    # then
    assert get_origin(alias) is Id


def test_is_value_class_of_a_value_class_is_true():
    # when
    marked = is_value_class(Money)
    # then
    assert marked


def test_is_value_class_of_a_plain_class_is_false():
    # when
    marked = is_value_class(Plain)
    # then
    assert not marked


@pytest.mark.parametrize("cls", [Entity, entities.Order], ids=["entity-base", "entity"])
def test_is_entity_class_of_entity_or_a_subclass_is_true(cls):
    # when
    marked = is_entity_class(cls)
    # then
    assert marked


@pytest.mark.parametrize("cls", [Money, Plain], ids=["value", "plain"])
def test_is_entity_class_of_a_value_or_plain_class_is_false(cls):
    # when
    marked = is_entity_class(cls)
    # then
    assert not marked
