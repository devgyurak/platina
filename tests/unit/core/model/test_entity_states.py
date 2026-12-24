"""Reads through a chain view and of a snapshot ``chain`` moved (#11; ``chain`` itself is #13)."""

import pytest

from platina import MovedSnapshotAccess
from tests.support.entities import Tag, read_field
from tests.support.relations import Order
from tests.support.snapshots import in_step_after_moving, loaded_row, view_of


def test_a_view_reads_the_latest_row_of_its_cell():
    # given
    tag = Tag.stub(label="a")
    view, cell = view_of(tag)
    # when
    cell.row = loaded_row(Tag.stub(id=tag.id, label="b"))
    # then
    assert (view.label, tag.label) == ("b", "a")


def test_a_view_compares_and_hashes_by_its_latest_row():
    # given
    tag = Tag.stub(label="a")
    view, cell = view_of(tag)
    latest = Tag.stub(id=tag.id, label="b")
    # when
    cell.row = loaded_row(latest)
    # then
    assert (view == latest, view == tag, hash(view) == hash(latest)) == (True, False, True)


def test_a_view_reads_the_relations_of_its_latest_row():
    # given
    order = Order.stub(show=None)
    # when
    view, _ = view_of(order)
    # then
    assert view.show is None


def test_repr_of_a_view_shows_the_latest_row():
    # given
    tag = Tag.stub(label="a")
    # when
    view, _ = view_of(tag)
    # then
    assert repr(view) == repr(tag)


@pytest.mark.parametrize("name", ["id", "number", "show"])
def test_reading_a_moved_snapshot_raises_moved_snapshot_access(name):
    # given
    order = Order.stub(number="A-1", show=None)
    # when / then
    with pytest.raises(MovedSnapshotAccess, match=f"Order.{name} was read") as raised:
        in_step_after_moving((order,), lambda: read_field(order, name))
    assert "c.original(order)" in str(raised.value.hint)
    assert (raised.value.entity, raised.value.field) == (Order, name)


@pytest.mark.parametrize("read", [hash, lambda tag: tag == tag, lambda tag: tag == 1])
def test_hashing_or_comparing_a_moved_snapshot_raises_moved_snapshot_access(read):
    # given
    tag = Tag.stub(label="a")
    # when / then
    with pytest.raises(MovedSnapshotAccess, match="that chain moved"):
        in_step_after_moving((tag,), lambda: read(tag))


def test_repr_of_a_moved_snapshot_does_not_raise():
    # given
    tag = Tag.stub(label="a")
    # when
    text = in_step_after_moving((tag,), lambda: repr(tag))
    # then
    assert text == repr(tag)


def test_a_moved_snapshot_can_be_read_after_the_step():
    # given
    tag = Tag.stub(label="a")
    # when
    in_step_after_moving((tag,), lambda: None)
    # then
    assert tag.label == "a"
