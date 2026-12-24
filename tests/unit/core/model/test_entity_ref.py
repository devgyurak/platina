"""``Entity.ref(id)``: a request to load a row, which raises on every read (#11, design 4.3)."""

from uuid import UUID

import pytest

from platina import UnloadedReference, UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.snapshot.storage import RefRow, state_of
from tests.support import relations
from tests.support.entities import ORDER_KEY, Counter, Order, Slug, Tag, read_field
from tests.support.snapshots import ref_of


@pytest.mark.parametrize("version", [None, 0, 3])
def test_ref_holds_the_key_and_the_expected_version_only(version):
    # when
    ref = Order.ref(ORDER_KEY, expected_version=version)
    # then
    assert type(ref) is Order
    assert state_of(ref) == RefRow(ColumnRef(Order, "id"), ORDER_KEY, version)


def test_ref_names_the_key_column_wherever_it_is_declared():
    # when
    state = state_of(Slug.ref(ORDER_KEY))
    # then
    assert state == RefRow(ColumnRef(Slug, "id"), ORDER_KEY)


@pytest.mark.parametrize("name", ["id", "number", "total", "version"])
def test_reading_a_column_of_a_ref_raises_unloaded_reference(name):
    # given
    ref = Order.ref(ORDER_KEY)
    # when / then
    with pytest.raises(UnloadedReference, match=r"was read on Order\.ref\(\.\.\.\)") as raised:
        read_field(ref, name)
    assert (raised.value.entity, raised.value.field) == (Order, name)


@pytest.mark.parametrize("name", ["items", "user"])
def test_reading_a_relation_of_a_ref_raises_unloaded_reference(name):
    # given
    ref = relations.Order.ref(ORDER_KEY)
    # when / then
    with pytest.raises(UnloadedReference, match=f"Order.{name} was read"):
        read_field(ref, name)


@pytest.mark.parametrize(
    "other",
    [Order.ref(ORDER_KEY), Order.stub(id=ORDER_KEY), None, 1],
    ids=["ref", "stub", "none", "int"],
)
def test_comparing_a_ref_raises_unloaded_reference(other):
    # given
    ref = Order.ref(ORDER_KEY)
    # when / then
    with pytest.raises(UnloadedReference, match="compared with =="):
        _ = ref == other


def test_comparing_a_loaded_row_with_a_ref_raises_unloaded_reference():
    # given
    loaded = Order.stub(id=ORDER_KEY)
    # when / then
    with pytest.raises(UnloadedReference, match="compared with =="):
        _ = loaded == Order.ref(ORDER_KEY)


def test_hashing_a_ref_raises_unloaded_reference():
    # given
    ref = Order.ref(ORDER_KEY)
    # when / then
    with pytest.raises(UnloadedReference, match="was hashed"):
        hash(ref)


@pytest.mark.parametrize(
    ("version", "text"),
    [
        (None, f"<Order ref: id={ORDER_KEY!r}>"),
        (0, f"<Order ref: id={ORDER_KEY!r}, expected_version=0>"),
        (3, f"<Order ref: id={ORDER_KEY!r}, expected_version=3>"),
    ],
)
def test_repr_of_a_ref_shows_the_request(version, text):
    # when
    shown = repr(Order.ref(ORDER_KEY, expected_version=version))
    # then
    assert shown == text


def test_the_error_of_a_ref_does_not_show_the_key():
    # given
    ref = Order.ref(ORDER_KEY)
    # when / then
    with pytest.raises(UnloadedReference) as raised:
        read_field(ref, "number")
    assert str(ORDER_KEY) not in str(raised.value)


@pytest.mark.parametrize("key", ["A-1", 5, b"x"])
def test_ref_with_a_key_of_another_type_raises_usage_error(key):
    # when / then
    with pytest.raises(UsageError, match=r"Order\.ref\(\) takes a value of type UUID"):
        ref_of(Order, key)


def test_ref_with_none_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match="needs a key, not None"):
        ref_of(Order, None)


def test_ref_of_an_identity_key_takes_an_int():
    # when
    state = state_of(ref_of(Counter, 7))
    # then
    assert state == RefRow(ColumnRef(Counter, "id"), 7)


def test_expected_version_without_a_version_column_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match=r"Tag has no version_column\(\)"):
        Tag.ref(ORDER_KEY, expected_version=1)


@pytest.mark.parametrize("version", ["3", True, 1.0])
def test_expected_version_that_is_not_an_int_raises_usage_error(version):
    # when / then
    with pytest.raises(UsageError, match="takes an int, not"):
        Order.ref(ORDER_KEY, expected_version=version)


def test_ref_accepts_the_id_of_a_loaded_row():
    # given
    loaded = Tag.stub()
    # when
    state = state_of(Tag.ref(loaded.id))
    # then
    assert state == RefRow(ColumnRef(Tag, "id"), UUID(int=loaded.id.int))
