"""``.set``, ``.delete()``, ``insert`` and ``emit``: what they record and what they refuse
(design 4.4, ADR-0010 Decision 4)."""

import copy
from decimal import Decimal

import pytest

from platina import (
    Changes,
    ConflictingWrites,
    MovedSnapshotAccess,
    UnloadedReference,
    UsageError,
    emit,
    insert,
)
from platina.core.changes.changes import record_of
from tests.support.changes import (
    Cart,
    CartChanged,
    Line,
    Tick,
    cart_with,
    first_child_values,
    new_cart,
    new_line,
    new_tick,
    shown,
    untyped_insert,
    untyped_set,
)
from tests.support.fields import Money
from tests.support.parcels import Box, new_parcel
from tests.support.snapshots import in_step_after_moving


def test_set_records_the_operations_of_one_row_and_changes_nothing_else():
    # given
    cart = cart_with(1, 2)
    first, second = cart.lines
    # when
    changes = cart.set(
        Cart.note.to("x"),
        Cart.price.path(Money.amount).add(Decimal(-1)),
        Cart.lines.update(first, Line.count.add(1)),
        Cart.lines.remove(second),
        Cart.lines.add(new_line(7)),
        Cart.ticks.add(new_tick(8)),
    )
    # then
    assert shown(changes) == [
        "update Cart note=x price.amount+=-1",
        "  update Line count+=1",
        "  remove Line",
        "  add Line count=7",
        "  add Tick count=8",
    ]
    assert (cart.note, cart.price.amount, len(cart.lines)) == (None, Decimal(10), 2)


def test_set_without_operations_and_update_without_operations_write_nothing():
    # given
    cart = cart_with(1)
    # when
    line = cart.lines[0]
    empty = Cart.lines.update(line)
    changes = [cart.set(), cart.set(empty), Changes(), cart.set(empty, Cart.lines.remove(line))]
    # then
    assert list(map(shown, changes)) == [[], [], [], ["update Cart", "  remove Line"]]


def test_a_child_write_alone_is_an_update_of_the_root():
    # given
    cart = cart_with()
    # when
    changes = cart.set(Cart.lines.add(new_line()))
    # then: the root's version is bumped (design 4.4)
    assert shown(changes) == ["update Cart", "  add Line count=1"]


def test_an_added_child_is_recorded_with_the_parent_key_and_stays_without_one():
    # given
    cart, line = cart_with(), new_line()
    # when
    changes = cart.set(Cart.lines.add(line))
    # then
    assert first_child_values(changes) == (line.id, cart.id, 1)
    with pytest.raises(UsageError, match=r"Line.cart_id has no value yet"):
        _ = line.cart_id


def test_delete_records_the_row_and_no_child():
    # given
    cart = cart_with(1, 2)
    # when
    changes = cart.delete()
    # then
    assert shown(changes) == ["delete Cart"]


def test_insert_records_a_new_root_with_its_children():
    # given
    cart, line = new_cart(), new_line(3)
    # when
    changes = insert(cart, Cart.lines.add(line), Cart.ticks.add(new_tick(4)))
    # then
    assert shown(changes) == ["insert Cart", "  add Line count=3", "  add Tick count=4"]
    assert first_child_values(changes) == (line.id, cart.id, 3)


def test_emit_records_an_event_and_no_write():
    # given
    event = CartChanged(cart_id=cart_with().id, number=1)
    # when
    changes = emit(event)
    # then
    assert (record_of(changes).events, shown(changes)) == ((event,), [])


def _loaded_child_of_another_root():
    return cart_with(1).lines[0]


@pytest.mark.parametrize(
    ("call", "message", "hint"),
    [
        (lambda: new_cart().set(Cart.count.to(1)), "called on a new Cart", "loaded row"),
        (lambda: new_cart().delete(), "called on a new Cart", "leave it out"),
        (lambda: insert(cart_with()), "got a loaded Cart", "`cart.set(...)`"),
        (lambda: insert(1), "takes a new entity, not int", "`insert(Payment(...))`"),
        (lambda: emit(cart_with()), "takes an event, not Cart", "@event"),
        (lambda: cart_with(1).lines[0].set(Line.count.to(1)), "owned child of Cart", "update(...)"),
        (lambda: cart_with(1).lines[0].delete(), "owned child of Cart", "remove(...)"),
        (lambda: insert(new_line()), "owned child of Cart", "add(...)"),
        (lambda: insert(cart_with(1).lines[0]), "owned child of Cart", "add(...)"),
        (lambda: new_line().set(Line.count.to(1)), "owned child of Cart", "update(...)"),
        (lambda: new_line().delete(), "owned child of Cart", "remove(...)"),
        (
            lambda: untyped_insert(new_cart(), Box.parcels.add(new_parcel())),
            "insert(...) of a Cart got an operation on Box.parcels",
            "`Cart.<owned relation>.add(...)`",
        ),
        (
            lambda: untyped_insert(new_cart(), Cart.lines.remove(cart_with(1).lines[0])),
            "insert(...) of a Cart got an operation on Cart.lines",
            "`Cart.<owned relation>.add(...)`",
        ),
        (lambda: untyped_insert(new_cart(), 1), "insert(...) of a Cart got a int", "new children"),
        (
            lambda: untyped_set(cart_with(), Box.parcels.add(new_parcel())),
            "got an operation on Box.parcels",
            "`Cart.<column>.to(...)`",
        ),
        (
            lambda: cart_with().set(Cart.lines.add(_loaded_child_of_another_root())),
            "add(...) got a loaded Line",
            "never moves",
        ),
        (
            lambda: cart_with().set(Cart.lines.update(new_line(), Line.count.to(1))),
            "update(...) got a new Line",
            "`Cart.lines.add(...)`",
        ),
        (
            lambda: cart_with().set(Cart.lines.remove(new_line())),
            "remove(...) got a new Line",
            "`Cart.lines.add(...)`",
        ),
        (
            lambda: cart_with(1).set(Cart.lines.remove(_loaded_child_of_another_root())),
            "got a Line of another Cart",
            "this Cart",
        ),
        (
            lambda: untyped_set(cart_with(), Line.count.to(1)),
            "got an operation on Line.count",
            "`Cart.<column>.to(...)`",
        ),
        (lambda: untyped_set(cart_with(), 1), "got a int", "operations on Cart"),
    ],
)  # fmt: skip
def test_misuse_of_a_write_fails_at_the_call(call, message, hint):
    # when
    with pytest.raises(UsageError) as raised:
        call()
    # then
    assert message in raised.value.args[0]
    assert hint in raised.value.hint


@pytest.mark.parametrize(
    "call",
    [
        lambda ref: ref.set(Cart.count.to(1)),
        lambda ref: ref.delete(),
        lambda ref: insert(ref),
        lambda ref: cart_with().set(Cart.lines.add(Line.ref(ref.__class__.stub().id))),
        lambda ref: cart_with().set(Cart.lines.update(Line.ref(Line.stub().id), Line.count.to(1))),
        lambda ref: cart_with().set(Cart.lines.remove(Line.ref(Line.stub().id))),
    ],
    ids=["set", "delete", "insert", "add", "update", "remove"],
)
def test_a_write_of_a_ref_is_an_unloaded_reference(call):
    # given
    ref = Cart.ref(Cart.stub().id)
    # when / then
    with pytest.raises(UnloadedReference, match="only a load request"):
        call(ref)


@pytest.mark.parametrize("write", [lambda c: c.set(Cart.count.to(1)), lambda c: c.delete()])
def test_a_write_of_a_moved_snapshot_is_refused(write):
    # given
    cart = cart_with()
    # when / then
    with pytest.raises(MovedSnapshotAccess, match="that chain moved"):
        in_step_after_moving((cart,), lambda: write(cart))


@pytest.mark.parametrize(
    ("call", "field"),
    [
        (lambda c: c.set(Cart.count.to(1), Cart.count.to(1)), "count"),
        (lambda c: c.set(Cart.count.to(1), Cart.count.add(1)), "count"),
        (lambda c: c.set(Cart.count.add(1), Cart.count.add(1)), "count"),
        (
            lambda c: c.set(
                Cart.price.to(Money(amount=Decimal(1))),
                Cart.price.path(Money.amount).add(Decimal(1)),
            ),
            "price",
        ),
        (
            lambda c: c.set(Cart.lines.update(c.lines[0], Line.count.to(1), Line.count.to(2))),
            "count",
        ),
    ],
    ids=["to-to", "to-add", "add-add", "value-and-part", "child"],
)
def test_one_field_written_twice_in_a_set_is_conflicting_writes(call, field):
    # given
    cart = cart_with(1)
    # when
    with pytest.raises(ConflictingWrites, match="is written twice in one step") as raised:
        call(cart)
    # then
    assert raised.value.field == field


@pytest.mark.parametrize(
    "call",
    [
        lambda c, new: c.set(Cart.lines.add(new), Cart.lines.add(new)),
        lambda c, new: c.set(Cart.lines.remove(c.lines[0]), Cart.lines.remove(c.lines[0])),
        lambda c, new: c.set(
            Cart.lines.remove(c.lines[0]), Cart.lines.update(c.lines[0], Line.count.to(1))
        ),
        lambda c, new: insert(new_cart(), Cart.lines.add(new), Cart.lines.add(new)),
        lambda c, new: c.set(*[Cart.lines.add(new)] * 2),
    ],
    ids=["add-add", "remove-remove", "remove-update", "insert", "one-operation-twice"],
)
def test_one_child_written_twice_is_conflicting_writes(call):
    # given
    cart, new = cart_with(1), new_line()
    # when / then
    with pytest.raises(ConflictingWrites, match="twice"):
        call(cart, new)


def test_a_copy_of_an_operation_is_a_second_write_of_the_same_child():
    # given
    add = Cart.lines.add(new_line())
    # when / then
    with pytest.raises(ConflictingWrites):
        cart_with().set(add, copy.copy(add))


def test_two_new_children_with_equal_values_are_two_rows():
    # given
    first, second = new_tick(1), new_tick(1)
    # when
    changes = cart_with().set(Cart.ticks.add(first), Cart.ticks.add(second))
    # then
    assert shown(changes) == ["update Cart", "  add Tick count=1", "  add Tick count=1"]


def test_a_child_stub_that_no_root_holds_is_not_a_child_of_this_root():
    # given
    tick = Tick.stub(id=1, count=1)
    # when / then
    with pytest.raises(UsageError, match="of another Cart"):
        cart_with().set(Cart.ticks.remove(tick))
