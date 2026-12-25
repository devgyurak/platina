"""Seal's happy path: design section 4.2's example (without ``Meta`` / ``@invariant``, E3)
seals into the ``EntityMap`` of ``platina.core.schema.entities`` (#9 part E2, ADR-0014).

Entities and events are in registry order. A column is named after its field, an embedded
field's parts ``<prefix><value field>`` in the value's field order, in declaration order; its
type is the type mapping's ``ColumnType``; its role is ``pk`` / ``fk`` / ``parent_fk`` /
``version`` or ``column`` (an embedded part and a server default included); an ``fk`` /
``parent_fk`` references its target entity and the pk carries ``generated``. Relations hold the
related entity, the key's field path (on the declaring entity for ``many_to_one``, on the child
otherwise) and the child's ``order_by`` path. An owned child's ``root`` is its aggregate root;
an event holds its aggregate root and the field holding the root's key. ``EntityMap.entity`` /
``.event`` find a class's entry, and a ``KeyError`` for a class not in the map.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

import pytest

from platina.core.expr.nodes import ServerNow
from platina.core.schema.entities import (
    ColumnInfo,
    EntityInfo,
    EventField,
    EventInfo,
    RelationInfo,
)
from platina.core.schema.mapping import ColumnType
from tests.support.seal import entity_classes, seal_modules, shop_module, table_shapes


def test_seal_keeps_the_entities_in_registry_order():
    # given
    shop = shop_module()
    # when
    sealed = seal_modules(shop)
    # then
    assert entity_classes(sealed) == (shop.User, shop.Order, shop.Item)


def test_seal_gives_each_entity_its_table_root_flag_and_key():
    # given
    shop = shop_module()
    # when
    sealed = seal_modules(shop)
    # then
    assert table_shapes(sealed) == (
        ("users", False, "id"),
        ("orders", True, "id"),
        ("items", False, "id"),
    )


def test_seal_maps_every_column_of_the_order_in_declaration_order():
    # given
    shop = shop_module()
    # when
    columns = seal_modules(shop).entity(shop.Order).columns
    # then
    assert columns == (
        ColumnInfo(
            name="id",
            path=("id",),
            type=ColumnType("uuid"),
            nullable=False,
            role="pk",
            references=None,
            generated="uuid7",
        ),
        ColumnInfo(
            name="number",
            path=("number",),
            type=ColumnType("varchar", length=20),
            nullable=False,
            role="column",
            references=None,
            generated=None,
            unique=True,
        ),
        ColumnInfo(
            name="status",
            path=("status",),
            type=ColumnType("enum_text", enum=shop.OrderStatus),
            nullable=False,
            role="column",
            references=None,
            generated=None,
        ),
        ColumnInfo(
            name="paid_with",
            path=("paid_with",),
            type=ColumnType("enum_text", enum=shop.PaymentMethod),
            nullable=True,
            role="column",
            references=None,
            generated=None,
        ),
        ColumnInfo(
            name="paid_at",
            path=("paid_at",),
            type=ColumnType("timestamptz"),
            nullable=True,
            role="column",
            references=None,
            generated=None,
        ),
        ColumnInfo(
            name="total_amount",
            path=("total", "amount"),
            type=ColumnType("numeric"),
            nullable=False,
            role="column",
            references=None,
            generated=None,
            embedded=shop.Money,
        ),
        ColumnInfo(
            name="total_currency",
            path=("total", "currency"),
            type=ColumnType("text"),
            nullable=False,
            role="column",
            references=None,
            generated=None,
            embedded=shop.Money,
        ),
        ColumnInfo(
            name="user_id",
            path=("user_id",),
            type=ColumnType("uuid"),
            nullable=False,
            role="fk",
            references=shop.User,
            generated=None,
        ),
        ColumnInfo(
            name="version",
            path=("version",),
            type=ColumnType("bigint"),
            nullable=False,
            role="version",
            references=None,
            generated=None,
        ),
        ColumnInfo(
            name="created_at",
            path=("created_at",),
            type=ColumnType("timestamptz"),
            nullable=False,
            role="column",
            references=None,
            generated=None,
            server_default=ServerNow(),
        ),
    )


def test_seal_maps_the_owned_item_with_its_parent_key_and_embedded_price():
    # given
    shop = shop_module()
    # when
    columns = seal_modules(shop).entity(shop.Item).columns
    # then
    assert columns == (
        ColumnInfo(
            name="id",
            path=("id",),
            type=ColumnType("uuid"),
            nullable=False,
            role="pk",
            references=None,
            generated="uuid7",
        ),
        ColumnInfo(
            name="order_id",
            path=("order_id",),
            type=ColumnType("uuid"),
            nullable=False,
            role="parent_fk",
            references=shop.Order,
            generated=None,
        ),
        ColumnInfo(
            name="sku",
            path=("sku",),
            type=ColumnType("varchar", length=40),
            nullable=False,
            role="column",
            references=None,
            generated=None,
        ),
        ColumnInfo(
            name="price_amount",
            path=("price", "amount"),
            type=ColumnType("numeric"),
            nullable=False,
            role="column",
            references=None,
            generated=None,
            embedded=shop.Money,
        ),
        ColumnInfo(
            name="price_currency",
            path=("price", "currency"),
            type=ColumnType("text"),
            nullable=False,
            role="column",
            references=None,
            generated=None,
            embedded=shop.Money,
        ),
        ColumnInfo(
            name="position",
            path=("position",),
            type=ColumnType("bigint"),
            nullable=False,
            role="column",
            references=None,
            generated=None,
        ),
    )


def test_seal_maps_the_order_relations_with_their_keys_and_order():
    # given
    shop = shop_module()
    # when
    relations = seal_modules(shop).entity(shop.Order).relations
    # then
    assert relations == (
        RelationInfo(
            name="user",
            kind="many_to_one",
            target=shop.User,
            key=("user_id",),
            nullable=False,
            order_by=None,
        ),
        RelationInfo(
            name="items",
            kind="owns_many",
            target=shop.Item,
            key=("order_id",),
            nullable=False,
            order_by=("position",),
        ),
    )


def test_seal_gives_the_owned_child_its_aggregate_root():
    # given
    shop = shop_module()
    # when
    sealed = seal_modules(shop)
    # then
    assert (sealed.entity(shop.Item).root, sealed.entity(shop.Order).root) == (shop.Order, None)


def test_seal_maps_the_user_whole():
    # given
    shop = shop_module()
    # when
    info = seal_modules(shop).entity(shop.User)
    # then
    assert info == EntityInfo(
        cls=shop.User,
        table="users",
        aggregate_root=False,
        key="id",
        columns=(
            ColumnInfo(
                name="id",
                path=("id",),
                type=ColumnType("uuid"),
                nullable=False,
                role="pk",
                references=None,
                generated="uuid7",
            ),
            ColumnInfo(
                name="name",
                path=("name",),
                type=ColumnType("text"),
                nullable=False,
                role="column",
                references=None,
                generated=None,
            ),
        ),
        relations=(),
        root=None,
    )


def test_seal_maps_the_event_to_its_aggregate_root():
    # given
    shop = shop_module()
    # when
    sealed = seal_modules(shop)
    # then
    assert sealed.events == (
        EventInfo(
            cls=shop.OrderPaid,
            name=f"{shop.__name__}.OrderPaid",
            aggregate=shop.Order,
            aggregate_field="order_id",
            fields=(
                EventField("order_id", UUID, ColumnType("uuid")),
                EventField("user_id", UUID, ColumnType("uuid")),
                EventField(
                    "total",
                    shop.Money,
                    None,
                    parts=(
                        EventField("amount", Decimal, ColumnType("numeric")),
                        EventField("currency", str, ColumnType("text")),
                    ),
                ),
                EventField("paid_at", datetime, ColumnType("timestamptz")),
            ),
        ),
    )


def test_entity_map_finds_an_event_by_class():
    # given
    shop = shop_module()
    # when
    info = seal_modules(shop).event(shop.OrderPaid)
    # then
    assert info.aggregate is shop.Order


@pytest.mark.parametrize("name", ["Money", "OrderPaid"], ids=["value", "event"])
def test_entity_map_entity_of_a_class_that_is_not_an_entity_raises_key_error(name):
    # given
    shop = shop_module()
    sealed = seal_modules(shop)
    # when / then
    with pytest.raises(KeyError):
        sealed.entity(shop.__dict__[name])


def test_entity_map_entity_of_an_entity_of_another_module_raises_key_error():
    # given
    sealed = seal_modules(shop_module())
    # when / then
    with pytest.raises(KeyError):
        sealed.entity(shop_module().Order)


def test_entity_map_event_of_an_entity_raises_key_error():
    # given
    shop = shop_module()
    sealed = seal_modules(shop)
    # when / then
    with pytest.raises(KeyError):
        sealed.event(shop.Order)
