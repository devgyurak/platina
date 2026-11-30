"""``Id[E]`` and ``is_value_class`` in the frozen schema layer (#9 part B1)."""

from typing import get_origin
from uuid import UUID

from platina.core.schema.types import Id, is_value_class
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
