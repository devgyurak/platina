"""``Entity.stub(...)``: a loaded snapshot for a test, which invents no values (#11, design 4.12)."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from platina import RelationNotLoaded, UnloadedReference, UsageError
from platina.core.snapshot.ids import is_fallback_id
from platina.core.snapshot.storage import LoadedRow, state_of
from tests.support import entities, relations
from tests.support.entities import OTHER_ORDER_KEY, Counter, Review, Tag, new_tag, read_field
from tests.support.fields import Money
from tests.support.relations import (
    Category,
    Comment,
    Hit,
    Item,
    Mark,
    Misnamed,
    Order,
    Post,
    Shelf,
    Show,
    Tally,
    User,
)
from tests.support.snapshots import stub

NOW = datetime(2026, 11, 24, tzinfo=UTC)


def test_stub_is_a_loaded_snapshot_holding_the_values_given():
    # when
    order = entities.Order.stub(number="A-1", total=Money(amount=Decimal(5)), version=3)
    # then
    assert isinstance(state_of(order), LoadedRow)
    assert (order.number, order.total.amount, order.version) == ("A-1", Decimal(5), 3)


def test_stub_fills_the_key_and_a_required_foreign_key_with_test_ids():
    # when
    order = entities.Order.stub()
    # then
    assert (is_fallback_id(order.id), is_fallback_id(order.user_id)) == (True, True)
    assert order.id != order.user_id


def test_two_stubs_have_different_keys():
    # when
    first, second = Tag.stub(label="a"), Tag.stub(label="a")
    # then
    assert (first == second, first.id == second.id) == (False, False)


@pytest.mark.parametrize(("cls", "name"), [(entities.Order, "note"), (Review, "author_id")])
def test_stub_applies_a_declared_default(cls, name):
    # when
    value = read_field(stub(cls), name)
    # then
    assert value is None


@pytest.mark.parametrize(
    ("cls", "name"),
    [
        (entities.Order, "number"),
        (entities.Order, "total"),
        (entities.Order, "version"),
        (entities.Order, "created_at"),
        (entities.Item, "order_id"),
        (Counter, "id"),
        (Hit, "counter_id"),
        (Mark, "author_id"),
    ],
    ids=["plain", "embedded", "version", "server", "parent", "identity", "int-fk", "nullable-fk"],
)
def test_reading_a_column_the_stub_was_not_given_raises_usage_error(cls, name):
    # given
    entity = stub(cls)
    # when / then
    with pytest.raises(UsageError, match=r"was not given to \w+\.stub\(\.\.\.\)") as raised:
        read_field(entity, name)
    assert f"stub({name}=...)" in str(raised.value.hint)


def test_hashing_an_identity_stub_without_its_key_says_to_pass_it():
    # when / then
    with pytest.raises(UsageError, match="has no key yet") as raised:
        hash(Counter.stub())
    assert "Counter.stub(id=...)" in str(raised.value.hint)


def test_a_stub_equals_another_with_the_same_values():
    # given
    first = Tag.stub(label="a")
    # when
    second = Tag.stub(id=first.id, label="a")
    # then
    assert (first == second, hash(first) == hash(second)) == (True, True)


def test_a_stub_needs_no_invocation():
    # when
    tag = Tag.stub(id=OTHER_ORDER_KEY)
    # then
    assert tag.id == OTHER_ORDER_KEY


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"statuss": 1}, "'statuss', which is not a field or relation of Order"),
        ({"number": 1}, r"stub\(number=\.\.\.\) takes a value of type str, not int"),
        ({"number": None}, r"stub\(number=\.\.\.\) got None"),
        ({"created_at": datetime(2026, 1, 1)}, "takes an aware datetime"),
    ],
    ids=["unknown", "type", "none", "naive"],
)
def test_stub_rejects_a_wrong_name_or_value(fields, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        stub(entities.Order, **fields)


def test_stub_accepts_none_for_a_nullable_column():
    # when
    order = entities.Order.stub(note=None, created_at=NOW)
    # then
    assert (order.note, order.created_at) == (None, NOW)


# --------------------------------------------------------------------------- relations


def test_owned_children_carry_the_key_of_the_root():
    # given
    item = Item.stub(sku="a")
    # when
    order = Order.stub(items=[item])
    # then
    assert (order.items[0].order_id, order.items[0].id) == (order.id, item.id)
    assert isinstance(order.items, tuple)


def test_the_child_given_to_a_stub_is_not_changed():
    # given
    item = Item.stub(sku="a")
    Order.stub(items=[item])
    # when / then
    with pytest.raises(UsageError, match="order_id was not given"):
        read_field(item, "order_id")


def test_an_owned_child_given_the_root_s_own_key_is_kept():
    # given
    item = Item.stub(order_id=OTHER_ORDER_KEY)
    # when
    order = Order.stub(id=OTHER_ORDER_KEY, items=[item])
    # then
    assert order.items[0] is item


def test_an_owned_child_keeps_its_own_relations():
    # given
    root = Order.stub(id=OTHER_ORDER_KEY)
    item = Item.stub(order=root)
    # when
    order = Order.stub(id=OTHER_ORDER_KEY, items=[item])
    # then
    assert order.items[0].order is root


def test_an_owned_child_of_another_root_raises_usage_error():
    # given
    item = Item.stub(order_id=OTHER_ORDER_KEY)
    # when / then
    with pytest.raises(UsageError, match="order_id is another Order's key"):
        Order.stub(items=[item])


def test_the_rows_of_a_collection_carry_the_key_of_its_parent():
    # given
    comment = Comment.stub(position=1)
    # when
    post = Post.stub(comments=[comment])
    # then
    assert (post.comments[0].post_id, post.comments[0].id) == (post.id, comment.id)
    assert comment.post_id != post.id


def test_a_row_given_the_key_of_its_parent_is_kept():
    # given
    comment = Comment.stub(post_id=OTHER_ORDER_KEY)
    # when
    post = Post.stub(id=OTHER_ORDER_KEY, comments=[comment])
    # then
    assert post.comments[0] is comment


@pytest.mark.parametrize(
    ("cls", "fields", "message"),
    [
        (Post, {"comments": [Comment.stub(post_id=OTHER_ORDER_KEY)]}, "another Post's key"),
        (Category, {"children": [Category.stub(parent_id=OTHER_ORDER_KEY)]}, "another Category's"),
        (Category, {"children": [Category.stub(parent=None)]}, "another Category's key"),
    ],
    ids=["given", "self-reference", "fixed-by-its-own-relation"],
)
def test_a_row_of_another_parent_raises_usage_error(cls, fields, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        stub(cls, **fields)


def test_a_default_key_gives_way_to_the_parent_s():
    # when
    root = Category.stub(children=[Category.stub()])
    # then
    assert root.children[0].parent_id == root.id


def test_a_child_that_gets_its_key_keeps_its_relations():
    # given
    leaf = Category.stub()
    # when
    root = Category.stub(children=[Category.stub(children=[leaf])])
    # then
    assert root.children[0].children[0].id == leaf.id


@pytest.mark.parametrize("copied", [lambda item: item, lambda item: Item.stub(id=item.id)])
def test_the_same_row_twice_in_a_collection_raises_usage_error(copied):
    # given
    item = Item.stub()
    items = [item, copied(item)]
    # when / then
    with pytest.raises(UsageError, match=r"Order\.stub\(items=\.\.\.\) got the same Item twice"):
        Order.stub(items=items)


def test_a_parent_without_a_key_leaves_the_child_s_key_out():
    # given
    tally = Tally.stub(marks=[Mark.stub()])
    # when / then
    with pytest.raises(UsageError, match="tally_id was not given"):
        read_field(tally.marks[0], "tally_id")


def test_a_child_of_a_parent_without_a_key_can_still_get_one():
    # given
    keyless = Tally.stub(marks=[Mark.stub()])
    # when
    tally = Tally.stub(id=9, marks=keyless.marks)
    # then
    assert tally.marks[0].tally_id == 9


def test_a_child_that_got_its_key_belongs_to_that_parent():
    # given
    post = Post.stub(comments=[Comment.stub()])
    # when / then
    with pytest.raises(UsageError, match="another Post's key"):
        Post.stub(comments=list(post.comments))


def test_rows_without_a_key_in_one_collection_are_different_rows():
    # when
    shelf = Shelf.stub(tallies=[Tally.stub(), Tally.stub()])
    # then
    assert len(shelf.tallies) == 2


@pytest.mark.parametrize(
    ("cls", "fields", "message", "hint"),
    [
        (Tally, {"marks": [Mark.stub(tally_id=5)]}, "Tally stub it refers to", "Tally.stub(id="),
        (
            Hit,
            {"counter": relations.Counter.stub(), "counter_id": 5},
            "Counter stub it refers to has no key",
            "Counter.stub(id=",
        ),
    ],
    ids=["collection", "single"],
)
def test_a_key_given_for_a_row_without_one_says_to_give_it(cls, fields, message, hint):
    # when / then
    with pytest.raises(UsageError, match=message) as raised:
        stub(cls, **fields)
    assert hint in str(raised.value.hint)


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("foreign", r"Misnamed\.foreign names Order\.user_id, which is not a column of Misnamed"),
        ("missing", r"Misnamed\.missing names a column that does not exist"),
        ("undefined", r"names a column that does not exist: name 'Later' is not defined"),
        ("text", r"Misnamed\.text names str, not its key column"),
    ],
)
def test_a_relation_that_names_no_key_column_raises_usage_error(name, message):
    # when / then
    with pytest.raises(UsageError, match=message) as raised:
        stub(Misnamed, **{name: User.stub()})
    assert (raised.value.entity, raised.value.field) == (Misnamed, name)


def test_the_hint_of_a_missing_parent_key_names_the_parent():
    # given
    item = Item.stub()
    # when / then
    with pytest.raises(UsageError) as raised:
        read_field(item, "order_id")
    assert "into the stub of its parent" in str(raised.value.hint)


def test_a_single_relation_sets_its_foreign_key():
    # given
    user = User.stub(name="Kim")
    # when
    order = Order.stub(user=user)
    # then
    assert (order.user is user, order.user_id == user.id) == (True, True)


def test_a_single_relation_given_none_sets_none():
    # when
    order = Order.stub(show=None)
    # then
    assert (order.show, order.show_id) == (None, None)


def test_a_single_relation_with_its_own_foreign_key_value_is_accepted():
    # given
    user = User.stub()
    # when
    order = Order.stub(user=user, user_id=user.id)
    # then
    assert order.user_id == user.id


def test_a_single_relation_that_contradicts_its_foreign_key_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match="got a user whose key is not the user_id it got"):
        Order.stub(user=User.stub(), user_id=OTHER_ORDER_KEY)


@pytest.mark.parametrize("name", ["items", "user", "show"])
def test_reading_a_relation_the_stub_was_not_given_raises_relation_not_loaded(name):
    # given
    order = Order.stub()
    # when / then
    with pytest.raises(RelationNotLoaded, match=f"Order.{name} is not loaded") as raised:
        read_field(order, name)
    assert f"Order.stub({name}=...)" in str(raised.value.hint)
    assert (raised.value.entity, raised.value.field) == (Order, name)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"items": Item.stub()}, "takes a list, not Item"),
        ({"items": "ab"}, "takes a list, not str"),
        ({"items": [User.stub()]}, "takes Item stubs, not User"),
        ({"user": None}, "takes User stubs, not NoneType"),
        ({"show": User.stub()}, "takes Show stubs, not User"),
    ],
    ids=["not-a-list", "string", "class", "none", "single-class"],
)
def test_stub_rejects_a_wrong_relation_value(fields, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        stub(Order, **fields)


def test_stub_rejects_a_new_entity_in_a_relation():
    # given
    new = relations.new_item()
    # when / then
    with pytest.raises(UsageError, match="takes loaded rows, and this Item is new"):
        Order.stub(items=[new])


def test_stub_rejects_a_ref_in_a_relation():
    # when / then
    with pytest.raises(UnloadedReference, match="A ref is only a load request"):
        Order.stub(show=Show.ref(OTHER_ORDER_KEY))


def test_a_self_reference_can_be_stubbed_both_ways():
    # given
    parent = Category.stub(parent=None)
    # when
    child = Category.stub(parent=parent, children=[])
    # then
    assert (child.parent_id, child.children) == (parent.id, ())


def test_a_stub_and_a_new_entity_with_the_same_values_are_equal():
    # given
    new = new_tag(key=OTHER_ORDER_KEY, label="a")
    # when
    loaded = Tag.stub(id=OTHER_ORDER_KEY, label="a")
    # then
    assert loaded == new
