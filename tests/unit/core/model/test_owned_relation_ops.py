"""``OwnedRelation.add`` / ``remove`` / ``update``: operations on an aggregate's children as data
(#9 part C2, ADR-0010).

``Order.items.add(item)`` is an ``AddOp`` and ``remove`` / ``update`` a ``RelOp``, each holding
``RelationRef(Order, "items")``, the kind, the child itself and, for ``update``, the child's
column operations in order. The call rejects what the types do not stop in untyped code: an item
that is not an entity of the child class, and an ``update`` operation that is not an ``Op`` of the
child (judged by the root owner of its reference, so a path through the child's embedded value is
the child's). Each is a ``UsageError`` naming the root class and the relation. The child class is
read from the annotation when the operation runs, so a child defined after the root works once it
exists, and an annotation whose ``E`` is not an entity class is rejected then. Which state the
child may be in (new, loaded, a ref) is #13's.
"""

from decimal import Decimal

import pytest

from platina import Entity, UsageError
from platina.core.changes.types import AddOp, RelOp, build_rel_op
from platina.core.expr.refs import RelationRef
from tests.support.fields import Money
from tests.support.operations import Wallet
from tests.support.relations import (
    Item,
    Order,
    add_before_and_after_defining_child,
    call_relation_op,
    declare_root_of_undefined_child,
    define_later_child,
    new_counter,
    new_item,
    new_order,
    new_user,
    root_whose_child_is_defined_as,
    root_whose_child_module_lacks_the_child,
)

ITEMS = RelationRef(Order, "items")

# --------------------------------------------------------------------------- add


def test_owned_relation_add_returns_an_add_op():
    # given
    item = new_item()
    # when
    op = Order.items.add(item)
    # then
    assert type(op) is AddOp


def test_owned_relation_add_holds_the_relation_kind_item_and_no_ops():
    # given
    item = new_item()
    # when
    op = Order.items.add(item)
    # then
    assert (op.ref, op.kind, op.item, op.ops) == (ITEMS, "add", item, ())


@pytest.mark.parametrize("name", ["add", "remove", "update"])
def test_owned_relation_op_holds_the_child_itself(name):
    # given
    item = new_item()
    # when
    op = call_relation_op(name, item)
    # then
    assert op.item is item  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- remove


def test_owned_relation_remove_returns_a_rel_op_that_is_not_an_add_op():
    # given
    item = new_item()
    # when
    op = Order.items.remove(item)
    # then
    assert type(op) is RelOp


def test_owned_relation_remove_holds_the_relation_kind_item_and_no_ops():
    # given
    item = new_item()
    # when
    op = Order.items.remove(item)
    # then
    assert (op.ref, op.kind, op.item, op.ops) == (ITEMS, "remove", item, ())


# --------------------------------------------------------------------------- update


def test_owned_relation_update_returns_a_rel_op_that_is_not_an_add_op():
    # given
    item = new_item()
    # when
    op = Order.items.update(item, Item.sku.to("S"))
    # then
    assert type(op) is RelOp


def test_owned_relation_update_holds_the_column_ops_in_order():
    # given
    item = new_item()
    price, sku = Item.price.to(Decimal(2)), Item.sku.to("S")
    # when
    op = Order.items.update(item, price, sku)
    # then
    assert (op.ref, op.kind, op.item, op.ops) == (ITEMS, "update", item, (price, sku))


def test_owned_relation_update_with_an_op_through_the_child_s_embedded_path_holds_it():
    """The root owner of ``Item.total.path(Money.amount)`` is ``Item``; its leaf is ``Money``."""
    # given
    item = new_item()
    through_path = Item.total.path(Money.amount).add(Decimal(2))
    # when
    op = Order.items.update(item, through_path)
    # then
    assert op.ops == (through_path,)


def test_owned_relation_update_without_ops_holds_no_ops():
    # given
    item = new_item()
    # when
    op = Order.items.update(item)
    # then
    assert (op.kind, op.ops) == ("update", ())


# --------------------------------------------------------------------------- the item


@pytest.mark.parametrize("name", ["add", "remove", "update"])
@pytest.mark.parametrize(
    "item",
    [1, "x", Money(amount=Decimal(1)), None],
    ids=["int", "str", "value", "none"],
)
def test_owned_relation_op_on_a_non_entity_raises_usage_error_naming_the_relation(name, item):
    # when / then
    with pytest.raises(UsageError) as raised:
        call_relation_op(name, item)
    assert (raised.value.entity, raised.value.field) == (Order, "items")


@pytest.mark.parametrize("name", ["add", "remove", "update"])
@pytest.mark.parametrize(
    "make",
    [new_user, new_order, new_counter],
    ids=["other-entity", "the-root", "identity-key-entity"],
)
def test_owned_relation_op_on_an_entity_of_another_class_raises_usage_error(name, make):
    # given
    other = make()
    # when / then
    with pytest.raises(UsageError) as raised:
        call_relation_op(name, other)
    assert (raised.value.entity, raised.value.field) == (Order, "items")


@pytest.mark.parametrize("name", ["add", "remove", "update"])
def test_owned_relation_op_on_the_child_class_itself_raises_usage_error(name):
    # when / then
    with pytest.raises(UsageError) as raised:
        call_relation_op(name, Item)
    assert (raised.value.entity, raised.value.field) == (Order, "items")


# --------------------------------------------------------------------------- update's ops


def test_owned_relation_update_with_a_relation_op_raises_usage_error():
    # given
    item = new_item()
    nested = Order.items.remove(item)
    # when / then
    with pytest.raises(UsageError, match="column operations") as raised:
        call_relation_op("update", item, nested)
    assert (raised.value.entity, raised.value.field) == (Order, "items")


def test_owned_relation_update_with_a_relation_op_of_the_child_class_raises_usage_error():
    """A ``RelOp`` whose reference is owned by ``Item`` passes an owner check; it is rejected
    for not being a column operation."""
    # given
    item = new_item()
    nested = build_rel_op(RelationRef(Item, "x"), "remove", item, ())
    # when / then
    with pytest.raises(UsageError, match="column operations") as raised:
        call_relation_op("update", item, nested)
    assert (raised.value.entity, raised.value.field) == (Order, "items")


@pytest.mark.parametrize("value", [1, "S", None], ids=["int", "str", "none"])
def test_owned_relation_update_with_a_value_raises_usage_error(value):
    # given
    item = new_item()
    # when / then
    with pytest.raises(UsageError) as raised:
        call_relation_op("update", item, value)
    assert (raised.value.entity, raised.value.field) == (Order, "items")


@pytest.mark.parametrize(
    "make_op",
    [
        lambda: Order.number.to("x"),
        lambda: Wallet.balance.path(Money.amount).add(Decimal(1)),
    ],
    ids=["the-root", "another-entity-s-path"],
)
def test_owned_relation_update_with_an_op_of_another_class_raises_usage_error(make_op):
    """An op through another entity's path is judged by its root owner (``Wallet``)."""
    # given
    item = new_item()
    op = make_op()
    # when / then
    with pytest.raises(UsageError) as raised:
        call_relation_op("update", item, op)
    assert (raised.value.entity, raised.value.field) == (Order, "items")


def test_owned_relation_update_with_an_invalid_op_after_a_valid_one_raises_usage_error():
    # given
    item = new_item()
    # when / then
    with pytest.raises(UsageError) as raised:
        call_relation_op("update", item, Item.sku.to("S"), Order.number.to("x"))
    assert (raised.value.entity, raised.value.field) == (Order, "items")


# --------------------------------------------------------------------------- the child class


def test_owned_relation_op_while_the_child_class_is_undefined_raises_usage_error():
    # given
    module = declare_root_of_undefined_child()
    root = module.get("Root")
    # when / then
    with pytest.raises(UsageError, match="not defined yet") as raised:
        root.children.add(new_item())
    assert (raised.value.entity, raised.value.field) == (root, "children")


def test_owned_relation_op_on_a_child_class_defined_after_the_root_is_built():
    # given
    module = declare_root_of_undefined_child()
    child = define_later_child(module)
    root = module.get("Root")
    # when
    op = root.children.add(child)
    # then
    assert (op.ref, op.item) == (RelationRef(root, "children"), child)


def test_owned_relation_op_resolves_the_child_class_on_every_call():
    # when
    seen = add_before_and_after_defining_child()
    # then
    assert "not defined yet" in seen.before
    assert (seen.op.ref, seen.op.item) == (RelationRef(seen.root, "children"), seen.child)  # type: ignore[attr-defined]


@pytest.mark.parametrize("later", [int, Money, Entity], ids=["int", "value-class", "entity-base"])
def test_owned_relation_op_whose_later_child_name_is_not_an_entity_raises_usage_error(later):
    """Class creation rejects an evaluated element that is not an entity; a name defined after the
    class is left to the call (and seal)."""
    # given
    root = root_whose_child_is_defined_as(later)
    # when / then
    with pytest.raises(UsageError, match="does not name an entity") as raised:
        root.children.add(new_item())
    assert (raised.value.entity, raised.value.field) == (root, "children")


def test_owned_relation_op_whose_child_annotation_stopped_evaluating_raises_usage_error():
    """``Owned[list[mod.Later]]`` passed class creation while ``mod`` was unbound; once ``mod`` is
    bound without ``Later`` the annotation no longer evaluates even in part."""
    # given
    root = root_whose_child_module_lacks_the_child()
    # when / then
    with pytest.raises(UsageError, match="not defined yet") as raised:
        root.children.add(new_item())
    assert (raised.value.entity, raised.value.field) == (root, "children")
