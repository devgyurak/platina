"""What a relation holds after a partial load, and what a chain knows about it (#14)."""

import pytest

from platina import Changes, RelationNotLoaded, UsageError, insert, step
from platina.core.snapshot.partial import CountedRows, ExistingRows, FilteredRows
from tests.support.changes import (
    Cart,
    Line,
    after_run,
    cart_holding,
    counts,
    in_block,
    line_of,
    lines_ref,
    new_line,
    post_with_comments_counted,
    run_chain,
)
from tests.support.parcels import Box, new_box, new_parcel, packed, shipment_counting
from tests.support.relations import Comment, Post
from tests.support.usecases import untyped


def counted(number: int) -> CountedRows:
    return CountedRows(lines_ref(), number)


def existing(found: bool) -> ExistingRows:
    return ExistingRows(lines_ref(), found)


def test_a_counted_relation_has_a_length_and_a_truth_value():
    # given
    cart, empty = cart_holding(counted(3)), cart_holding(counted(0))
    # when
    read = (len(cart.lines), bool(cart.lines), len(empty.lines), bool(empty.lines))
    # then
    assert read == (3, True, 0, False)


def test_an_existing_relation_has_a_truth_value():
    # when
    read = bool(cart_holding(existing(True)).lines), bool(cart_holding(existing(False)).lines)
    # then
    assert read == (True, False)


@pytest.mark.parametrize("held", [counted(3), existing(True)], ids=["count", "exists"])
@pytest.mark.parametrize(
    "read",
    [
        lambda lines: lines[0],
        lambda lines: lines[:1],
        lambda lines: list(lines),
        lambda lines: 1 in lines,
        lambda lines: list(reversed(lines)),
        lambda lines: lines.index(1),
        lambda lines: lines.count(1),
    ],
    ids=["item", "slice", "iter", "in", "reversed", "index", "count"],
)
def test_the_rows_of_a_partial_load_are_not_loaded(held, read):
    # given
    cart = cart_holding(held)
    # when / then
    with pytest.raises(RelationNotLoaded, match=r"of Cart\.lines was loaded, not its rows"):
        read(cart.lines)


@pytest.mark.parametrize(
    "read",
    [lambda lines: lines[0], lambda lines: list(lines), lambda lines: 1 in lines],
    ids=["item", "iter", "in"],
)
def test_a_read_of_rows_that_were_only_counted_shows_its_line(read):
    # when
    with pytest.raises(RelationNotLoaded) as raised:
        read(cart_holding(counted(3)).lines)
    # then
    where = raised.value.location
    assert where is not None
    assert where.file == "tests/unit/core/snapshot/test_partial.py"
    assert where.function == "<lambda>"


def test_the_length_of_an_existence_shows_what_to_load():
    # when
    with pytest.raises(RelationNotLoaded) as raised:
        len(cart_holding(existing(True)).lines)
    # then
    assert "only the existence of a row of Cart.lines was loaded, not its length" in str(
        raised.value
    )
    assert "load `Cart.lines.count()` instead of `Cart.lines.exists()`" in str(raised.value)


def test_a_partial_relation_shows_what_it_knows():
    # when
    shown = f"{counted(3)} {existing(True)} {existing(False)}"
    # then
    assert shown == "<3 row(s), not loaded> <some rows, not loaded> <no row, not loaded>"


# --------------------------------------------------------------------------- in a chain


def test_a_count_follows_the_rows_a_step_adds_and_removes():
    # given
    cart = cart_holding(counted(3))
    line = line_of(cart)
    # when
    _, view = run_chain(
        (cart,),
        lambda cart: cart.set(Cart.lines.add(Line(count=1)), Cart.lines.add(Line(count=2))),
        lambda cart: cart.set(Cart.lines.remove(line), Cart.count.to(len(cart.lines))),
    )
    # then
    assert (len(view.lines), view.count, len(cart.lines)) == (4, 5, 3)


def test_a_count_is_never_less_than_zero():
    # given
    cart = cart_holding(counted(0))
    line = line_of(cart)
    # when
    _, view = run_chain((cart,), lambda cart: cart.set(Cart.lines.remove(line)))
    # then
    assert len(view.lines) == 0


@pytest.mark.parametrize("held", [counted(3), existing(True)], ids=["count", "exists"])
def test_a_deleted_root_still_shows_what_a_partial_load_said(held):
    # given
    cart = cart_holding(held)
    # when
    truth = after_run(cart, lambda cart: cart.delete(), lambda c, view: bool(view.lines))
    # then
    assert truth


def test_a_count_of_rows_no_root_owns_is_unknown_after_one_was_inserted():
    # given
    post = post_with_comments_counted(2)
    # when / then
    with pytest.raises(UsageError, match=r"Post\.comments was read after an earlier step"):
        after_run(
            post,
            lambda post: insert(Comment(post_id=post.id, position=3)),
            lambda c, view: len(view.comments),
        )


@pytest.mark.parametrize("found", [True, False])
def test_a_row_exists_after_a_step_added_one(found):
    # when
    _, view = run_chain(
        (cart_holding(existing(found)),), lambda cart: cart.set(Cart.lines.add(Line(count=1)))
    )
    # then
    assert bool(view.lines)


def test_an_existence_is_unknown_after_a_step_removed_a_row():
    # given
    cart = cart_holding(existing(True))
    line = line_of(cart)
    # when / then
    with pytest.raises(UsageError, match="was read after an earlier step"):
        after_run(
            cart,
            lambda cart: cart.set(Cart.lines.remove(line)),
            lambda c, view: bool(view.lines),
        )


def test_filtered_rows_stay_after_a_step_that_writes_none_of_them():
    # when
    _, view = run_chain(
        (cart_holding(FilteredRows, 1, 2),), lambda cart: cart.set(Cart.count.to(9))
    )
    # then
    assert counts(view.lines) == [1, 2]
    assert isinstance(untyped(view.lines), FilteredRows)


def test_filtered_rows_of_a_deleted_root_stay_filtered():
    # when
    rows = after_run(
        cart_holding(FilteredRows, 1, 2),
        lambda cart: cart.delete(),
        lambda c, view: (counts(view.lines), type(untyped(view.lines))),
    )
    # then
    assert rows == ([1, 2], FilteredRows)


def test_filtered_rows_with_a_row_that_is_passed_too_stay_filtered():
    # given
    cart = cart_holding(FilteredRows, 1, 2)
    # when
    rows = in_block(
        (cart, cart.lines[0]), lambda c, view, _: (counts(view.lines), type(untyped(view.lines)))
    )
    # then
    assert rows == ([1, 2], FilteredRows)


def test_filtered_rows_lose_the_row_a_step_removes():
    # when
    _, view = run_chain(
        (cart_holding(FilteredRows, 1, 2),),
        lambda cart: cart.set(Cart.lines.remove(cart.lines[0])),
        lambda cart: cart.set(Cart.count.to(len(cart.lines))),
    )
    # then
    assert (counts(view.lines), view.count) == ([2], 1)


@pytest.mark.parametrize(
    "write",
    [
        lambda cart: cart.set(Cart.lines.add(new_line())),
        lambda cart: cart.set(Cart.lines.update(cart.lines[0], Line.count.to(9))),
    ],
    ids=["added", "updated"],
)
@pytest.mark.parametrize(
    "first",
    [lambda cart: Changes(), lambda cart: cart.set(Cart.lines.remove(cart.lines[1]))],
    ids=["as-loaded", "after-one-was-removed"],
)
def test_filtered_rows_are_unknown_after_a_step_that_may_change_which_match(first, write):
    # when / then
    with pytest.raises(UsageError, match="was read after an earlier step"):
        after_run(
            cart_holding(FilteredRows, 1, 2),
            first,
            lambda c, view: (c.run(step(write), view), list(view.lines)),
        )


def test_a_count_of_rows_no_root_owns_is_unknown_after_a_step_wrote_one():
    # given
    post, comment = post_with_comments_counted(2), Comment.stub()
    # when / then
    with pytest.raises(UsageError, match=r"Post\.comments was read after an earlier step"):
        after_run(post, lambda post: comment.delete(), lambda c, view: len(view.comments))


@pytest.mark.parametrize(
    "write",
    [
        lambda box: box.delete(),
        lambda box: box.set(Box.parcels.remove(box.parcels[0])),
        lambda box: box.set(Box.parcels.add(new_parcel())),
        lambda box: new_box(),
    ],
    ids=["deleted-with-its-root", "removed", "added", "inserted-with-its-root"],
)
def test_a_count_of_rows_another_root_owns_is_unknown_after_that_root_was_written(write):
    # given
    box, _ = packed()
    # when / then
    with pytest.raises(UsageError, match=r"Shipment\.parcels was read after an earlier step"):
        after_run(
            shipment_counting(2), lambda shipment: write(box), lambda c, view: len(view.parcels)
        )


def test_a_count_of_rows_no_root_owns_stays_after_a_step_wrote_something_else():
    # given
    post = post_with_comments_counted(2)
    # when
    length = after_run(post, lambda post: Post.stub().delete(), lambda c, view: len(view.comments))
    # then
    assert length == 2


def test_a_relation_that_was_not_loaded_shows_the_line_that_read_it():
    # when
    with pytest.raises(RelationNotLoaded) as raised:
        Cart.stub().lines  # noqa: B018 - the read is what is tested
    # then
    where = raised.value.location
    assert where is not None
    assert where.file == "tests/unit/core/snapshot/test_partial.py"
    assert where.function == "test_a_relation_that_was_not_loaded_shows_the_line_that_read_it"
