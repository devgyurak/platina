"""``chain``: views, what each step sees, the final difference and what is refused (design 4.6)."""

from decimal import Decimal

import pytest

from platina import (
    ChainClosed,
    Changes,
    ConflictingWrites,
    MovedSnapshotAccess,
    RelationNotLoaded,
    UsageError,
    chain,
    emit,
    insert,
    step,
)
from platina.core.changes.changes import record_of
from tests.support.changes import (
    Cart,
    Line,
    Tick,
    add_one,
    after_a_step_that_cannot_follow,
    after_block,
    after_run,
    built,
    cart_with,
    changed,
    counts,
    in_block,
    in_step,
    move,
    new_cart,
    new_item,
    new_line,
    note_the_count,
    other,
    positions,
    records_counts,
    remove_line,
    rename_with_a_chain_of_its_own,
    run_chain,
    shown,
    weights,
)
from tests.support.entities import read_field
from tests.support.fields import Money
from tests.support.parcels import Box, Claim, Crate, Delay, Parcel, Shipment, Size, packed
from tests.support.relations import Comment, Item, Mark, Order, Post, Shelf, Tally, User


def test_a_step_sees_what_the_steps_before_it_wrote():
    # given
    cart = cart_with(count=10)
    # when
    changes, view = run_chain(
        (cart,),
        lambda cart: cart.set(Cart.count.to(cart.count * 2)),
        lambda cart: cart.set(Cart.note.to(str(cart.count))),
    )
    # then
    assert shown(changes) == ["update Cart count=20 note=20"]
    assert (view.count, view.note, cart.count) == (20, "20", 10)


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (Cart.count.to(5), Cart.count.add(2), "count=7"),
        (Cart.count.add(5), Cart.count.add(2), "count+=7"),
        (Cart.count.add(5), Cart.count.to(2), "count=2"),
        (Cart.count.to(5), Cart.count.to(2), "count=2"),
        (
            Cart.price.path(Money.amount).add(Decimal(1)),
            Cart.price.path(Money.amount).add(Decimal(2)),
            "price.amount+=3",
        ),
        (
            Cart.price.to(Money(amount=Decimal(5), currency="USD")),
            Cart.price.path(Money.amount).add(Decimal(2)),
            f"price={Money(amount=Decimal(7), currency='USD')}",
        ),
        (
            Cart.price.path(Money.amount).add(Decimal(2)),
            Cart.price.to(Money(amount=Decimal(5))),
            f"price={Money(amount=Decimal(5))}",
        ),
    ],
)
def test_two_writes_of_one_column_become_one(first, second, expected):
    # when
    changes, _ = run_chain(
        (cart_with(),), lambda cart: cart.set(first), lambda cart: cart.set(second)
    )
    # then
    assert shown(changes) == [f"update Cart {expected}"]


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        (
            lambda c: c.set(Cart.lines.update(c.lines[1], Line.count.add(1))),
            ["update Cart", "  add Line count=4"],
        ),
        (lambda c: c.set(Cart.lines.remove(c.lines[1])), []),
        (
            lambda c: c.set(Cart.lines.update(c.lines[0], Line.count.to(9))),
            ["update Cart", "  add Line count=3", "  update Line count=9"],
        ),
    ],
    ids=["update-the-new-one", "remove-the-new-one", "update-a-loaded-one"],
)
def test_a_later_step_writes_a_child_an_earlier_one_added(second, expected):
    # given
    cart = cart_with(1)
    # when
    changes, _ = run_chain((cart,), lambda cart: cart.set(Cart.lines.add(Line(count=3))), second)
    # then
    assert shown(changes) == expected


def test_a_child_without_a_key_yet_is_the_same_row_in_every_later_step():
    # when
    changes, view = run_chain(
        (cart_with(),),
        lambda cart: cart.set(Cart.ticks.add(Tick(count=1)), Cart.ticks.add(Tick(count=1))),
        lambda cart: cart.set(Cart.ticks.update(cart.ticks[1], Tick.count.add(1))),
        lambda cart: cart.set(Cart.ticks.update(cart.ticks[1], Tick.count.add(1))),
        lambda cart: cart.set(Cart.ticks.remove(cart.ticks[0])),
    )
    # then
    assert shown(changes) == ["update Cart", "  add Tick count=3"]
    assert counts(view.ticks) == [3]


def test_the_view_shows_an_added_child_with_its_parent_key():
    # given
    cart = cart_with()
    # when
    _, view = run_chain((cart,), lambda cart: cart.set(Cart.lines.add(Line(count=3))))
    # then
    assert (view.lines[0].cart_id, view.lines[0].count) == (cart.id, 3)


def test_set_then_delete_is_the_delete():
    # when
    changes, view = run_chain(
        (cart_with(1, count=4),),
        lambda cart: cart.set(Cart.count.to(5), Cart.lines.add(Line(count=1))),
        lambda cart: cart.delete(),
    )
    # then: the view of a deleted row stays readable (ADR-0010)
    assert (shown(changes), view.count) == (["delete Cart"], 5)


@pytest.mark.parametrize(
    "write", [lambda c: c.set(Cart.count.to(1)), lambda c: c.delete()], ids=["set", "delete"]
)
def test_writing_a_row_an_earlier_step_deleted_is_refused(write):
    # when / then
    with pytest.raises(UsageError, match="a Cart that an earlier step of the chain deleted"):
        run_chain((cart_with(),), lambda cart: cart.delete(), write)


def test_writing_a_child_an_earlier_step_removed_is_refused():
    # when / then: `c.original` gives an unmarked object of the removed line
    with pytest.raises(UsageError, match="a Line that an earlier step of the chain deleted"):
        in_block(
            (cart_with(1),),
            lambda c, view: (
                c.run(remove_line, view, view.lines[0]),
                c.run(remove_line, view, c.original(view).lines[0]),
            ),
        )


def test_a_step_that_cannot_follow_leaves_the_chain_as_it_was():
    # when
    result = after_a_step_that_cannot_follow(cart_with(1, count=3))
    # then
    assert result == (["update Cart", "  remove Line"], 3, 0)


def test_events_of_every_step_are_kept_in_order():
    # given
    cart = cart_with()
    events = [changed(cart, 1), changed(cart, 2), changed(cart, 3)]
    # when
    changes, _ = run_chain(
        (cart,), lambda _: emit(events[0]) + emit(events[1]), lambda _: emit(events[2])
    )
    # then
    assert list(record_of(changes).events) == events


def test_one_new_entity_inserted_by_two_steps_is_conflicting_writes():
    # given
    new = new_cart()
    # when / then
    with pytest.raises(ConflictingWrites, match="inserted twice"):
        run_chain((cart_with(),), lambda _: insert(new), lambda _: insert(new))


def test_a_new_child_removed_and_added_again_is_conflicting_writes():
    # given
    line = new_line()
    # when / then
    with pytest.raises(ConflictingWrites, match="inserted twice"):
        run_chain(
            (cart_with(),),
            lambda cart: cart.set(Cart.lines.add(line)),
            lambda cart: cart.set(Cart.lines.remove(cart.lines[0])),
            lambda cart: cart.set(Cart.lines.add(line)),
        )


# --------------------------------------------------------------------------- related rows


def test_a_change_of_a_row_shows_through_the_relations_of_the_others():
    # given
    user = User.stub(name="a")
    order = Order.stub(user=user)
    # when
    _, (view, _) = run_chain((order, user), lambda order, user: user.set(User.name.to("b")))
    # then
    assert view.user.name == "b"


def test_a_relation_whose_key_was_written_is_not_read_stale():
    # given
    order, other = Order.stub(user=User.stub()), User.stub()
    # when
    _, view = run_chain((order,), lambda order: order.set(Order.user_id.to(other.id)))
    # then
    with pytest.raises(UsageError, match=r"Order.user was read after an earlier step") as raised:
        _ = view.user
    assert not isinstance(raised.value, RelationNotLoaded)


def test_a_relation_to_a_deleted_row_is_not_read_stale():
    # given
    user = User.stub()
    order = Order.stub(user=user)
    # when
    _, (view, _) = run_chain((order, user), lambda order, user: user.delete())
    # then
    with pytest.raises(UsageError, match=r"Order.user was read after"):
        _ = view.user


def test_a_collection_that_a_new_row_joined_is_not_read_stale():
    # given
    post = Post.stub(comments=[])
    # when
    _, view = run_chain((post,), lambda post: insert(Comment(post_id=post.id, position=1)))
    # then
    with pytest.raises(UsageError, match=r"Post.comments was read after an earlier step"):
        _ = view.comments


def test_a_collection_keeps_its_rows_when_a_new_row_joined_another():
    # given
    post, other = Post.stub(comments=[]), Post.stub()
    # when
    _, view = run_chain((post,), lambda _: insert(Comment(post_id=other.id, position=1)))
    # then
    assert list(view.comments) == []


def test_a_row_of_another_class_with_the_same_key_column_changes_no_collection():
    # given
    ship = Shipment.stub(parcels=[])
    # when
    _, view = run_chain((ship,), lambda ship: insert(Delay(shipment_id=ship.id)))
    # then
    assert list(view.parcels) == []


def test_a_row_that_left_a_collection_makes_it_unreadable():
    # given
    comment = Comment.stub(position=1)
    post = Post.stub(comments=[comment])
    # when
    _, (view, _) = run_chain(
        (post, comment), lambda post, comment: comment.set(Comment.post_id.to(Post.stub().id))
    )
    # then
    with pytest.raises(UsageError, match=r"Post.comments was read after"):
        _ = view.comments


def test_a_deleted_row_leaves_a_loaded_collection():
    # given
    first, second = Comment.stub(position=1), Comment.stub(position=2)
    post = Post.stub(comments=[first, second])
    # when
    _, (view, _) = run_chain((post, first), lambda post, first: first.delete())
    # then
    assert positions(view.comments) == [2]


def test_a_related_row_that_is_passed_too_is_read_through_the_other():
    # given
    user = User.stub(name="a")
    order = Order.stub(user=user, items=[])
    # when: no step has written the user yet
    name = in_block((order, user), lambda c, order, user: order.user.name)
    # then
    assert name == "a"


def test_an_owned_child_that_is_passed_too_is_read_through_its_root():
    # given
    box, _ = packed()
    # when
    weight = in_block((box, box.parcels[0]), lambda c, box, parcel: box.parcels[0].weight)
    # then
    assert weight == 1


@pytest.mark.parametrize(
    "write",
    [
        lambda box, ship: box.set(Box.parcels.add(Parcel(shipment_id=ship.id, weight=1))),
        lambda box, ship: insert(
            Box(label="n"), Box.parcels.add(Parcel(shipment_id=ship.id, weight=1))
        ),
    ],
    ids=["added", "inserted-with-its-root"],
)
def test_a_new_owned_child_that_joined_another_collection_is_not_read_stale(write):
    # given
    box, _ = packed()
    # when
    _, (_, view) = run_chain((box, Shipment.stub(parcels=[])), write)
    # then
    with pytest.raises(UsageError, match=r"Shipment.parcels was read after an earlier step"):
        _ = view.parcels


@pytest.mark.parametrize(
    "write",
    [lambda box, *_: box.delete(), lambda box, *_: box.set(Box.parcels.remove(box.parcels[0]))],
    ids=["with-its-root", "itself"],
)
def test_a_deleted_owned_child_is_not_read_through_the_other_rows(write):
    # given
    box, parcel = packed()
    ship = Shipment.stub(parcels=[parcel, Parcel.stub(weight=2)])
    # when
    _, (_, ship_view, claim_view) = run_chain((box, ship, Claim.stub(parcel=parcel)), write)
    # then
    assert weights(ship_view.parcels) == [2]
    with pytest.raises(UsageError, match=r"Claim.parcel was read after"):
        _ = claim_view.parcel


def test_a_deleted_root_still_shows_the_children_it_had():
    # when: read in the block, where the marks are
    shown_rows = after_run(
        packed()[0], lambda box: box.delete(), lambda c, view: weights(view.parcels)
    )
    # then
    assert shown_rows == [1]


@pytest.mark.parametrize("with_shipment", [False, True], ids=["alone", "listed-elsewhere"])
def test_an_alias_of_a_child_that_went_with_its_root_is_refused(with_shipment):
    # given
    box, parcel = packed()
    child = box.parcels[0]
    given = (box, Shipment.stub(parcels=[parcel]))[: 1 + with_shipment]
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Parcel.weight was read"):
        after_run(given, lambda box, *_: box.delete(), lambda c, *_: child.weight)


def test_a_child_read_from_the_view_is_refused_after_it_went_with_its_root():
    # given
    box, parcel = packed()
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Parcel.weight was read"):
        in_block(
            (box, Shipment.stub(parcels=[parcel])),
            lambda c, box, ship: (
                child := box.parcels[0],
                c.run(step(lambda box: box.delete()), box),
                child.weight,
            ),
        )


def test_a_related_row_whose_children_were_written_stays_readable():
    # given: the item's order, whose items are not loaded
    item = Item.stub(order=Order.stub(number="n"))
    # when
    number = after_run(
        item,
        lambda item: item.order.set(Order.items.add(new_item())),
        lambda c, view: view.order.number,
    )
    # then
    assert number == "n"


def test_a_relation_that_became_unreadable_stays_so_in_later_steps():
    # given
    ship = Shipment.stub(parcels=[])
    # when
    _, (_, view) = run_chain(
        (packed()[0], ship),
        lambda box, ship: box.set(Box.parcels.add(Parcel(shipment_id=ship.id, weight=1))),
        lambda box, ship: box.set(Box.label.to("b")),
    )
    # then
    with pytest.raises(UsageError, match=r"Shipment.parcels was read after"):
        _ = view.parcels


def test_a_relation_to_no_row_stays_none_after_a_step():
    # when
    _, (_, view) = run_chain(
        (packed()[0], Claim.stub(parcel=None)), lambda box, claim: box.set(Box.label.to("b"))
    )
    # then
    assert view.parcel is None


def test_a_row_that_stayed_in_a_collection_leaves_it_readable():
    # given
    post = Post.stub(comments=[Comment.stub(position=1)])
    # when
    _, view = run_chain(
        (post,), lambda post: post.comments[0].set(Comment.position.to(5)), lambda _: Changes()
    )
    # then
    assert positions(view.comments) == [5]


def test_a_step_that_reads_builds_on_a_write_through_the_original():
    # when
    changes, count = in_block(
        (cart_with(count=1),),
        lambda c, view: (
            c.run(add_one, view),
            c.run(add_one, c.original(view)),
            c.run(note_the_count, view),
            (c.changes, view.count),
        )[-1],
    )
    # then
    assert (shown(changes), count) == (["update Cart count+=2 note=3"], 3)


def test_two_parts_of_a_value_and_then_the_value_become_the_value():
    # given
    size = Size(width=9, height=9)
    # when
    changes, view = run_chain(
        (Crate.stub(size=Size(width=1, height=1)),),
        lambda crate: crate.set(
            Crate.size.path(Size.width).add(1), Crate.size.path(Size.height).add(1)
        ),
        lambda crate: crate.set(Crate.size.to(size)),
    )
    # then
    assert (shown(changes), view.size) == ([f"update Crate size={size}"], size)


# --------------------------------------------------------------------------- entities beside it


def test_an_entity_that_is_not_in_the_chain_is_written_and_then_refused():
    # given
    other = cart_with(count=5)
    # when
    changes = in_block((cart_with(),), lambda c, view: (c.run(add_one, other), c.changes)[-1])
    # then
    assert shown(changes) == ["update Cart count+=1"]
    with pytest.raises(MovedSnapshotAccess, match=r"Cart.set\(...\) was called on a snapshot"):
        in_block((cart_with(),), lambda c, view: (c.run(add_one, other), c.run(add_one, other)))


@pytest.mark.parametrize(
    "second",
    [
        lambda cart: cart.set(Cart.lines.remove(cart.lines[0])),
        lambda cart: cart.delete(),
    ],
    ids=["removed", "deleted-with-its-root"],
)
def test_a_child_that_a_chain_added_and_deleted_is_not_forgotten(second):
    # when
    result = step(
        lambda cart: run_chain(
            (cart,), lambda cart: cart.set(Cart.lines.add(Line(count=1))), second
        )[0]
    )(cart_with())
    # then: a new entity that is written nowhere would be a UsageError
    assert "  add Line count=1" not in shown(result)


def test_a_child_that_an_inner_chain_added_and_removed_is_not_added_again():
    # given
    line = new_line()
    add = step(lambda cart: cart.set(Cart.lines.add(line)))
    settle = step(
        lambda cart: in_block(
            (cart,),
            lambda c, view: (
                c.run(add, view),
                c.run(remove_line, view, view.lines[0]),
                c.changes,
            )[-1],
        )
    )
    # when / then
    with pytest.raises(ConflictingWrites, match="one new Line is inserted twice"):
        in_block((cart_with(),), lambda c, view: (c.run(settle, view), c.run(add, view)))


# --------------------------------------------------------------------------- stale names


def test_an_alias_of_the_original_is_refused_in_the_block():
    # given
    cart = cart_with()
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Cart.count was read"):
        in_block((cart,), lambda c, view: cart.count)


def test_an_alias_of_a_written_child_is_refused():
    # given
    cart = cart_with(1)
    line = cart.lines[0]
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Line.count was read"):
        after_run(
            cart,
            lambda cart: cart.set(Cart.lines.update(line, Line.count.to(5))),
            lambda c, view: line.count,
        )


def test_an_alias_of_a_written_row_two_relations_away_is_refused():
    # given
    mark = Mark.stub(tally_id=1, author_id=User.stub().id)
    shelf = Shelf.stub(tallies=[Tally.stub(id=1, marks=[mark])])
    held = shelf.tallies[0].marks[0]
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Mark.author_id was read"):
        after_run(
            shelf,
            lambda shelf: shelf.tallies[0].marks[0].set(Mark.author_id.to(None)),
            lambda c, view: held.author_id,
        )


@pytest.mark.parametrize(
    "write",
    [
        lambda box, held: box.set(Box.parcels.update(other(held), Parcel.weight.to(9))),
        lambda box, held: box.delete(),
    ],
    ids=["written", "deleted-with-its-root"],
)
def test_an_alias_is_refused_when_its_row_changes_after_the_relation_became_unreadable(write):
    # given: the claim no longer points at the parcel when a later step changes it
    box, parcel = packed()
    claim = Claim.stub(parcel=parcel)
    held = claim.parcel
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Parcel.weight was read"):
        after_run(
            claim,
            lambda claim: claim.set(Claim.parcel_id.to(None)),
            lambda c, view: (
                c.run(step(lambda claim: write(box, held)), view),
                read_field(held, "weight"),
            ),
        )


def test_an_alias_of_a_row_that_left_a_collection_two_relations_away_is_refused():
    # given
    mark = Mark.stub(tally_id=1, author_id=None)
    shelf = Shelf.stub(tallies=[Tally.stub(id=1, marks=[mark])])
    held = shelf.tallies[0].marks[0]
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Mark.tally_id was read"):
        after_run(
            shelf,
            lambda shelf: other(held).set(Mark.tally_id.to(2)),
            lambda c, view: held.tally_id,
        )


def test_a_passed_row_two_relations_away_is_read_through_the_first():
    # given
    mark = Mark.stub(tally_id=1, author_id=None)
    shelf = Shelf.stub(tallies=[Tally.stub(id=1, marks=[mark])])
    # when
    author = in_block(
        (shelf, shelf.tallies[0].marks[0]),
        lambda c, view, _: view.tallies[0].marks[0].author_id,
    )
    # then
    assert author is None


def test_a_row_read_from_a_view_is_refused_when_a_step_changes_it_and_moves_it_away():
    # given: the comment is passed too, so the post's view holds an object of its own for it
    post = Post.stub(comments=[Comment.stub(position=1)])
    there = Post.stub(comments=[])
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Comment.position was read"):
        in_block(
            (post, post.comments[0]),
            lambda c, view, comment: (
                seen := view.comments[0],
                c.run(
                    step(
                        lambda comment: comment.set(
                            Comment.position.to(9), Comment.post_id.to(there.id)
                        )
                    ),
                    comment,
                ),
                seen.position,
            ),
        )


def test_one_row_in_two_views_stays_one_object():
    # given
    user = User.stub(name="a")
    first, second = Order.stub(user=user, items=[]), Order.stub(user=user, items=[])
    # when: a step writes the user, and both views get a new object for it
    same = after_run(
        (first, second),
        lambda first, second: first.user.set(User.name.to("b")),
        lambda c, first, second: first.user is second.user,
    )
    # then
    assert same


def test_one_passed_row_in_two_views_stays_one_object():
    # given
    user = User.stub(name="a")
    first, second = Order.stub(user=user, items=[]), Order.stub(user=user, items=[])
    # when
    same = in_block(
        (first, second, first.user), lambda c, first, second, _: first.user is second.user
    )
    # then
    assert same


def test_an_alias_between_two_passed_rows_is_refused_when_its_row_changes():
    # given: the tally is not passed, but it leads from the shelf to the mark, which is
    mark = Mark.stub(tally_id=1, author_id=None)
    shelf = Shelf.stub(tallies=[Tally.stub(id=1, marks=[mark])])
    tally = shelf.tallies[0]
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Tally.shelf_id was read"):
        after_run(
            (shelf, tally.marks[0]),
            lambda shelf, _: other(tally).set(Tally.shelf_id.to(None)),
            lambda c, *_: tally.shelf_id,
        )


def test_aliases_of_rows_no_step_changed_stay_readable():
    # given
    order, cart = Order.stub(user=User.stub(name="a"), items=[]), cart_with(1, 2)
    user, line = order.user, cart.lines[1]
    # when
    read = after_run(
        (order, cart),
        lambda order, cart: (
            order.set(Order.number.to("m"))
            + cart.set(Cart.lines.update(cart.lines[0], Line.count.to(9)))
        ),
        lambda c, *_: (user.name, line.count),
    )
    # then
    assert read == ("a", 2)


# --------------------------------------------------------------------------- two chains


@pytest.mark.parametrize(
    "read",
    [
        lambda c, view: view.user.name,
        lambda c, view: c.original(view).user.name,
        lambda c, view: c.run(
            step(lambda order: order.set(Order.number.to(order.user.name))), view
        ),
    ],
    ids=["view", "original", "step"],
)
def test_a_row_that_an_earlier_chain_changed_is_refused_in_the_next(read):
    # given
    order = Order.stub(user=User.stub(name="a"), items=[])
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"User.name was read"):
        in_step(lambda: (rename_with_a_chain_of_its_own(order.user), in_block((order,), read)))


def test_a_row_that_a_chain_inside_the_block_changed_is_refused_through_the_view():
    # given
    order = Order.stub(user=User.stub(name="a"), items=[])
    user = order.user
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"User.name was read"):
        in_block(
            (order,),
            lambda c, view: (rename_with_a_chain_of_its_own(user), view.user.name),
        )


def test_a_row_that_leads_to_a_passed_one_stays_refused_after_an_earlier_chain():
    # given: the tally was moved by a chain of its own; the next one gets its shelf and its mark
    mark = Mark.stub(tally_id=1, author_id=None)
    shelf = Shelf.stub(tallies=[Tally.stub(id=1, marks=[mark])])
    tally = shelf.tallies[0]
    held = tally.marks[0]
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"Tally.id was read"):
        in_step(
            lambda: (
                move(tally),
                in_block((shelf, held), lambda c, view, _: view.tallies[0].id),
            )
        )


def test_a_moved_row_stays_refused_when_a_step_writes_what_it_shows():
    # given: another object for the order's user, which the step writes
    order = Order.stub(user=User.stub(name="a"), items=[])
    other = User.stub(id=order.user.id, name="a")
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=r"User.name was read"):
        in_step(
            lambda: (
                rename_with_a_chain_of_its_own(order.user),
                after_run(
                    order,
                    lambda order: other.set(User.name.to("c")),
                    lambda c, view: view.user.name,
                ),
            )
        )


def test_original_gives_the_row_before_the_chain():
    # given
    cart = cart_with(1, count=3)
    # when
    original = after_run(
        cart,
        lambda cart: cart.set(Cart.count.to(9), Cart.lines.update(cart.lines[0], Line.count.to(9))),
        lambda c, view: (c.original(view).count, c.original(view).lines[0].count),
    )
    # then
    assert original == (3, 1)


@pytest.mark.parametrize("given", [cart_with(), new_line(), 1, None])
def test_original_of_anything_but_a_view_of_the_chain_is_refused(given):
    # when / then
    with pytest.raises(UsageError, match="takes an entity this chain returned"):
        in_block((cart_with(),), lambda c, view: c.original(given))


def test_original_of_another_chains_view_is_refused():
    # given
    _, other = run_chain((cart_with(),))
    # when / then
    with pytest.raises(UsageError, match="takes an entity this chain returned"):
        in_block((cart_with(),), lambda c, view: c.original(other))


def test_the_originals_are_readable_again_after_the_step():
    # given
    cart = cart_with(count=3)
    # when
    run_chain((cart,), lambda cart: cart.set(Cart.count.to(4)))
    # then
    assert cart.count == 3


# --------------------------------------------------------------------------- views


@pytest.mark.parametrize("write", [lambda v: v.set(Cart.count.to(1)), lambda v: v.delete()])
def test_a_write_on_a_view_in_the_block_is_refused(write):
    # when
    with pytest.raises(UsageError, match="outside its steps") as raised:
        in_block((cart_with(),), lambda c, view: write(view))
    # then
    assert not isinstance(raised.value, ChainClosed)


@pytest.mark.parametrize("write", [lambda v: v.set(Cart.count.to(1)), lambda v: v.delete()])
def test_a_write_on_a_view_after_the_block_is_chain_closed(write):
    # when / then
    with pytest.raises(ChainClosed, match="after its block"):
        after_block((cart_with(),), lambda c, view: write(view))


def test_a_view_is_read_after_the_block():
    # when
    count = after_block((cart_with(count=3),), lambda c, view: view.count)
    # then
    assert count == 3


def test_run_after_the_block_is_chain_closed():
    # when / then
    with pytest.raises(ChainClosed, match="after the chain block"):
        after_block((cart_with(),), lambda c, view: c.run(lambda: None))


def test_a_view_in_any_argument_becomes_a_snapshot():
    # given
    seen = []
    # when
    in_block(
        (cart_with(count=3),),
        lambda c, view: c.run(records_counts, seen, view, b=view),
    )
    # then
    assert seen == [3, 3]


# --------------------------------------------------------------------------- what chain takes


@pytest.mark.parametrize(
    ("given", "message"),
    [
        (lambda: (1,), "takes loaded entities, not int"),
        (lambda: (new_cart(),), "got a new Cart"),
        (lambda: (Cart.ref(Cart.stub().id),), "called on a ref"),
        (lambda: (cart_with(),) * 2, "got one Cart twice"),
        (lambda: run_chain((cart_with(),))[1:], "of a chain after its block"),
    ],
    ids=["value", "new", "ref", "twice", "view-of-another-chain"],
)
def test_chain_refuses_what_is_not_a_loaded_row(given, message):
    # given
    snapshots = given()
    # when / then
    with pytest.raises(UsageError, match=message):
        in_block(snapshots, lambda c, *views: None)


def test_a_missing_optional_row_stays_none():
    # when
    view = in_block((cart_with(), None), lambda c, cart, missing: missing)
    # then
    assert view is None


def test_chain_outside_a_step_is_refused():
    # when / then
    with pytest.raises(UsageError, match="outside a step"):
        chain(cart_with()).__enter__()


def test_a_block_is_entered_once():
    # given
    block = chain(cart_with())
    # when / then
    with pytest.raises(UsageError, match="entered once"):
        in_step(lambda: (block.__enter__(), block.__enter__()))


@pytest.mark.parametrize("returned", [None, Changes(), 1])
def test_run_refuses_a_function_that_is_not_a_step(returned):
    # when / then
    with pytest.raises(UsageError, match="not the result of a step"):
        in_block((cart_with(),), lambda c, view: c.run(lambda: returned))


def test_a_chain_inside_a_step_of_a_chain():
    # when
    changes, view = run_chain(
        (cart_with(count=1),),
        lambda cart: cart.set(Cart.count.add(1)),
        lambda cart: in_block(
            (cart,),
            lambda c, view: (
                c.run(add_one, view),
                c.run(add_one, view),
                c.changes,
            )[-1],
        ),
    )
    # then
    assert (shown(changes), view.count) == (["update Cart count+=3"], 4)


def test_reading_a_field_of_a_new_entity_after_the_chain_is_not_affected():
    # given
    line = built(lambda: Line(count=2))
    # when
    run_chain((cart_with(),), lambda cart: cart.set(Cart.lines.add(line)))
    # then
    assert read_field(line, "count") == 2
