"""``+``: the changes of one step, collected (design 4.4)."""

import pytest

from platina import Changes, ConflictingWrites, StepResult, emit, insert
from platina.core.changes.changes import record_of
from tests.support.changes import (
    Cart,
    Line,
    cart_with,
    changed,
    new_cart,
    new_line,
    plus,
    shown,
)
from tests.support.parcels import Box, Parcel, packed


def test_plus_keeps_the_rows_and_the_events_in_order():
    # given
    first, second = cart_with(), cart_with()
    events = [changed(first, 1), changed(first, 2)]
    # when
    changes = first.set(Cart.count.to(1)) + emit(events[0]) + second.delete() + emit(events[1])
    # then
    assert shown(changes) == ["update Cart count=1", "delete Cart"]
    assert list(record_of(changes).events) == events


def test_plus_joins_the_writes_of_one_row():
    # given
    cart = cart_with(1)
    line = cart.lines[0]
    # when
    changes = (
        cart.set(Cart.count.to(1))
        + cart.set(Cart.note.to("x"), Cart.lines.update(line, Line.count.add(1)))
        + cart.set(Cart.lines.add(new_line(5)))
    )
    # then
    assert shown(changes) == [
        "update Cart count=1 note=x",
        "  update Line count+=1",
        "  add Line count=5",
    ]


def test_plus_joins_two_updates_of_one_child():
    # given
    box, _ = packed()
    parcel = box.parcels[0]
    # when
    changes = box.set(Box.parcels.update(parcel, Parcel.weight.add(1))) + box.set(
        Box.parcels.update(parcel, Parcel.shipment_id.to(None))
    )
    # then
    assert shown(changes) == ["update Box", "  update Parcel weight+=1 shipment_id=None"]


def test_plus_joins_two_snapshots_of_one_row_by_their_key():
    # given
    cart = cart_with()
    same = Cart.stub(id=cart.id)
    # when / then
    with pytest.raises(ConflictingWrites, match=r"Cart.count is written twice"):
        _ = cart.set(Cart.count.to(1)) + same.set(Cart.count.to(1))


def test_plus_leaves_its_operands_as_they_are():
    # given
    left, right = cart_with().set(Cart.count.to(1)), cart_with().delete()
    # when
    _ = left + right
    # then
    assert (shown(left), shown(right)) == (["update Cart count=1"], ["delete Cart"])


@pytest.mark.parametrize(
    ("other", "message"),
    [
        (lambda c: c.delete(), "one Cart is deleted twice in one step"),
        (lambda c: c.set(Cart.count.to(1)), "one Cart is deleted and written with .set"),
        (lambda c: c.set(Cart.lines.add(new_line())), "one Cart is deleted and written"),
    ],
    ids=["delete", "set", "child"],
)
@pytest.mark.parametrize("order", [1, -1], ids=["delete-first", "delete-last"])
def test_a_deleted_row_written_in_the_same_step_is_conflicting_writes(other, message, order):
    # given
    cart = cart_with()
    left, right = (cart.delete(), other(cart))[::order]
    # when / then
    with pytest.raises(ConflictingWrites, match=message):
        _ = left + right


@pytest.mark.parametrize(
    "again",
    [
        lambda cart, line: insert(cart),
        lambda cart, line: insert(new_cart(), Cart.lines.add(line)),
        lambda cart, line: cart_with().set(Cart.lines.add(line)),
    ],
    ids=["root", "child-of-another-new-root", "child-of-a-loaded-root"],
)
def test_one_new_entity_inserted_twice_is_conflicting_writes(again):
    # given
    cart, line = new_cart(), new_line()
    # when / then
    with pytest.raises(ConflictingWrites, match="twice"):
        _ = insert(cart, Cart.lines.add(line)) + again(cart, line)


@pytest.mark.parametrize("other", [1, None, StepResult(Changes())])
def test_plus_takes_only_changes(other):
    # when / then
    with pytest.raises(TypeError, match="unsupported operand"):
        plus(Changes(), other)


def test_two_step_results_have_no_plus():
    # when / then
    with pytest.raises(TypeError, match="unsupported operand"):
        plus(StepResult(Changes()), StepResult(Changes()))


def test_changes_is_immutable():
    # when / then
    with pytest.raises(AttributeError, match="Changes is immutable"):
        Changes().events = ()  # type: ignore[attr-defined]
