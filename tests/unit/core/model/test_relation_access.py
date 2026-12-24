"""Entities with relations: construction, equality, instance and class access (#9 part C2).

Relations are not constructor parameters and take no part in ``__eq__``, ``__hash__`` or
``__repr__`` (design 4.2). Reading a relation on an instance raises ``NotImplementedError``
naming #11, which delivers loading; writing or deleting one is a ``UsageError`` (an entity is
immutable). Class access gives one immutable object per relation: an ``OwnedRelation`` for
``owns_many``, a ``Relation`` for ``one_to_many`` and a ``RelColumn`` for ``many_to_one``, whose
reference is ``RelationRef(owner, name)``. A relation on a class no ``Entity`` claimed raises on
class access, like ``Col``.
"""

import copy
import inspect
import pickle

import pytest

from platina import OwnedRelation, Relation, RelColumn, UsageError
from platina.core.expr.refs import RelationRef
from platina.core.model.relations import relation_ref
from tests.support.entities import read_field
from tests.support.fields import parameter_shapes
from tests.support.relations import (
    Category,
    Hit,
    Item,
    Order,
    Post,
    Unclaimed,
    call_order,
    new_entity,
    new_order,
    new_user,
    two_equal_orders,
)

REQUIRED = inspect.Parameter.empty
KW = inspect.Parameter.KEYWORD_ONLY

# --------------------------------------------------------------------------- construction


@pytest.mark.parametrize("name", ["items", "user", "show"])
def test_entity_constructor_rejects_a_relation(name):
    # when / then
    with pytest.raises(TypeError, match=r"^Order\("):
        call_order(**{name: None})


def test_entity_constructor_rejects_a_list_for_an_owned_relation():
    # when / then
    with pytest.raises(TypeError, match=r"^Order\("):
        call_order(items=[])


def test_entity_constructor_rejects_an_entity_for_a_many_to_one():
    # given
    user = new_user()
    # when / then
    with pytest.raises(TypeError, match=r"^Order\("):
        call_order(user=user)


def test_entity_signature_lists_no_relation():
    # when
    shapes = parameter_shapes(Order)
    # then
    assert shapes == [("number", KW, REQUIRED), ("user_id", KW, REQUIRED), ("show_id", KW, None)]


def test_entity_signature_of_a_child_with_a_many_to_one_lists_no_relation():
    # when
    shapes = parameter_shapes(Item)
    # then
    assert shapes == [
        ("sku", KW, REQUIRED),
        ("price", KW, REQUIRED),
        ("position", KW, REQUIRED),
        ("total", KW, REQUIRED),
    ]


@pytest.mark.parametrize(
    ("kind", "entity"), [("post", Post), ("category", Category), ("hit", Hit), ("item", Item)]
)
def test_entity_with_relations_is_built(kind, entity):
    # when
    built = new_entity(kind)
    # then
    assert type(built) is entity


# --------------------------------------------------------------------------- equality and repr


def test_entity_with_relations_equal_by_columns_is_equal():
    # given
    left, right = two_equal_orders()
    # when
    equal = left == right
    # then
    assert equal is True


def test_entity_with_relations_equal_by_columns_has_equal_hash():
    # given
    left, right = two_equal_orders()
    # when
    hashes = (hash(left), hash(right))
    # then
    assert hashes[0] == hashes[1]


@pytest.mark.parametrize("name", ["items=", "user=", "show="])
def test_entity_repr_names_no_relation(name):
    # given
    order = new_order()
    # when
    text = repr(order)
    # then
    assert name not in text


def test_entity_repr_names_the_columns_of_an_entity_with_relations():
    # given
    order = new_order()
    # when
    text = repr(order)
    # then
    assert text.startswith("Order(id=")
    assert "number='A-1'" in text


# --------------------------------------------------------------------------- instance access


@pytest.mark.parametrize(
    ("kind", "entity", "name"),
    [
        ("order", "Order", "items"),
        ("order", "Order", "user"),
        ("order", "Order", "show"),
        ("item", "Item", "order"),
        ("post", "Post", "comments"),
        ("category", "Category", "parent"),
        ("category", "Category", "children"),
        ("hit", "Hit", "counter"),
    ],
    ids=[
        "owns-many",
        "many-to-one",
        "nullable",
        "parent",
        "one-to-many",
        "self",
        "self-list",
        "int-fk",
    ],
)
def test_new_entity_relation_read_raises_usage_error(kind, entity, name):
    # given
    instance = new_entity(kind)
    # when / then
    with pytest.raises(UsageError, match="which has no loaded relations") as raised:
        read_field(instance, name)
    assert str(raised.value).startswith(f"{entity}.{name} was read on a new {entity}")
    assert (type(raised.value), raised.value.field) == (UsageError, name)


@pytest.mark.parametrize("name", ["items", "user"])
def test_entity_relation_assignment_raises_usage_error(name):
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        setattr(order, name, ())
    assert (raised.value.entity, raised.value.field) == (Order, name)


@pytest.mark.parametrize("name", ["items", "user"])
def test_entity_relation_object_setattr_raises_usage_error(name):
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        object.__setattr__(order, name, ())
    assert (raised.value.entity, raised.value.field) == (Order, name)


@pytest.mark.parametrize("name", ["items", "user"])
def test_entity_relation_object_delattr_raises_usage_error(name):
    """``object.__delattr__`` skips the entity's ``__delattr__`` and reaches the descriptor."""
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        object.__delattr__(order, name)
    assert (raised.value.entity, raised.value.field) == (Order, name)


@pytest.mark.parametrize("name", ["items", "user"])
def test_entity_relation_deletion_raises_usage_error(name):
    # given
    order = new_order()
    # when / then
    with pytest.raises(UsageError) as raised:
        delattr(order, name)
    assert (raised.value.entity, raised.value.field) == (Order, name)


# --------------------------------------------------------------------------- class access


@pytest.mark.parametrize(
    ("relation", "kind"),
    [
        (Order.items, OwnedRelation),
        (Post.comments, Relation),
        (Category.children, Relation),
        (Order.user, RelColumn),
        (Order.show, RelColumn),
        (Item.order, RelColumn),
        (Category.parent, RelColumn),
        (Hit.counter, RelColumn),
    ],
    ids=[
        "owns-many",
        "one-to-many",
        "self-list",
        "many-to-one",
        "nullable",
        "parent",
        "self",
        "int-fk",
    ],
)
def test_entity_relation_class_access_is_its_kind(relation, kind):
    # when
    is_kind = isinstance(relation, kind)
    # then
    assert is_kind is True


def test_entity_one_to_many_class_access_is_not_an_owned_relation():
    # when
    owned = isinstance(Post.comments, OwnedRelation)
    # then
    assert owned is False


def test_entity_owned_relation_class_access_is_a_relation():
    # when
    relation = isinstance(Order.items, Relation)
    # then
    assert relation is True


def test_entity_many_to_one_class_access_is_not_a_relation():
    # when
    relation = isinstance(Order.user, Relation)
    # then
    assert relation is False


@pytest.mark.parametrize("name", ["items", "user", "show"])
def test_entity_relation_class_access_returns_the_same_object_each_time(name):
    # when
    first, second = read_field(Order, name), read_field(Order, name)
    # then
    assert first is second


@pytest.mark.parametrize(
    ("relation", "owner", "name"),
    [
        (Order.items, Order, "items"),
        (Post.comments, Post, "comments"),
        (Order.user, Order, "user"),
        (Category.parent, Category, "parent"),
    ],
    ids=["owns-many", "one-to-many", "many-to-one", "self"],
)
def test_entity_relation_ref_names_the_owner_and_the_relation(relation, owner, name):
    # when
    ref = relation_ref(relation)
    # then
    assert ref == RelationRef(owner, name)


@pytest.mark.parametrize(
    ("relation", "text"),
    [
        (Order.items, "<OwnedRelation Order.items>"),
        (Post.comments, "<Relation Post.comments>"),
        (Order.user, "<RelColumn Order.user>"),
    ],
    ids=["owns-many", "one-to-many", "many-to-one"],
)
def test_entity_relation_class_access_repr_names_its_kind_and_field(relation, text):
    # when
    shown = repr(relation)
    # then
    assert shown == text


CLASS_ACCESS = pytest.mark.parametrize(
    ("relation", "owner", "name"),
    [
        (Order.items, Order, "items"),
        (Post.comments, Post, "comments"),
        (Order.user, Order, "user"),
    ],
    ids=["owns-many", "one-to-many", "many-to-one"],
)


@CLASS_ACCESS
@pytest.mark.parametrize("attribute", ["__platina_ref__", "owner"], ids=["declared-slot", "new"])
def test_entity_relation_class_access_attribute_write_raises_usage_error(
    relation, owner, name, attribute
):
    # when / then
    with pytest.raises(UsageError) as raised:
        setattr(relation, attribute, RelationRef(Post, "comments"))
    assert (raised.value.entity, raised.value.field) == (owner, name)


@CLASS_ACCESS
def test_entity_relation_class_access_declared_slot_deletion_raises_usage_error(
    relation, owner, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        delattr(relation, "__platina_ref__")
    assert (raised.value.entity, raised.value.field) == (owner, name)


def test_relation_on_an_unclaimed_class_raises_usage_error_on_class_access():
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Unclaimed.user
    assert (raised.value.entity, raised.value.field) == (Unclaimed, "user")


@pytest.mark.parametrize("copier", [copy.copy, copy.deepcopy], ids=["copy", "deepcopy"])
@pytest.mark.parametrize(
    "access",
    [Order.items, Post.comments, Order.user],
    ids=["owned-relation", "relation", "rel-column"],
)
def test_entity_relation_class_access_copy_is_the_same_object(copier, access):
    """A class access is immutable, so ``copy`` and ``deepcopy`` give it back (maintainer,
    2026-11-30)."""
    # when
    copied = copier(access)
    # then
    assert copied is access


@pytest.mark.parametrize(
    ("access", "name"),
    [(Order.items, "items"), (Post.comments, "comments"), (Order.user, "user")],
    ids=["owned-relation", "relation", "rel-column"],
)
def test_entity_relation_class_access_pickle_raises_usage_error_when_dumped(access, name):
    """Pickling fails at ``dumps``, not later at ``loads`` (maintainer, 2026-12-01)."""
    # when / then
    with pytest.raises(UsageError, match="is a class access and is not pickled") as raised:
        pickle.dumps(access)
    assert raised.value.field == name


def test_entity_relation_class_access_pickle_hint_says_to_read_it_again():
    # when / then
    with pytest.raises(UsageError) as raised:
        pickle.dumps(Order.items)
    assert "`Order.items`" in str(raised.value.hint)


@pytest.mark.parametrize(
    "access",
    [Order.items, Post.comments, Order.user],
    ids=["owned-relation", "relation", "rel-column"],
)
def test_entity_relation_class_access_pickle_hint_promises_no_operation(access):
    """A relation that is not owned builds no operation, and an owned one's holds an entity, which
    is not pickled either: the hint only says where to read it again."""
    # when / then
    with pytest.raises(UsageError) as raised:
        pickle.dumps(access)
    assert "operation" not in str(raised.value.hint)
