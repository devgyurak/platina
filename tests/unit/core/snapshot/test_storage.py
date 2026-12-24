"""The storage of an entity's values (#9 part B2): ``NewRow`` / ``LoadedRow`` and ``read``.

A column without a value holds ``UNSET``, an enum singleton distinct from ``None``. ``read``
returns the raw stored value, ``UNSET`` included; turning ``UNSET`` into a ``UsageError`` is the
entity's descriptor's job, not storage's.
"""

import dataclasses

import pytest

from platina import UsageError
from platina.core.snapshot.storage import UNSET, LoadedRow, NewRow, instance_of, read
from tests.support.entities import Counter, read_field
from tests.support.snapshots import set_relation


def test_unset_is_its_enum_s_only_member():
    # when
    members = list(type(UNSET))
    # then
    assert members == [UNSET]


def test_unset_repr_is_unset_in_angle_brackets():
    # when
    text = repr(UNSET)
    # then
    assert text == "<unset>"


@pytest.mark.parametrize("row", [NewRow, LoadedRow], ids=["new", "loaded"])
def test_read_returns_the_stored_value(row):
    # given
    state = row(("A-1", None))
    # when
    stored = read(state, 0)
    # then
    assert stored == "A-1"


@pytest.mark.parametrize("row", [NewRow, LoadedRow], ids=["new", "loaded"])
def test_read_returns_none_as_stored(row):
    # given
    state = row(("A-1", None))
    # when
    stored = read(state, 1)
    # then
    assert stored is None


def test_a_loaded_row_with_relations_is_hashable():
    # given
    rows = LoadedRow((1,), {"items": ()}), LoadedRow((1,), {"items": ()})
    # when / then
    assert (rows[0] == rows[1], hash(rows[0]) == hash(rows[1])) == (True, True)


def test_an_unset_column_of_a_row_that_is_not_a_stub_has_no_value_yet():
    # given
    counter = instance_of(Counter, LoadedRow((UNSET, "a")))
    # when / then
    with pytest.raises(UsageError, match=r"Counter\.id has no value yet"):
        read_field(counter, "id")


def test_read_returns_unset_raw():
    # given
    state = NewRow(("A-1", UNSET))
    # when
    stored = read(state, 1)
    # then
    assert stored is UNSET


@pytest.mark.parametrize("row", [NewRow, LoadedRow], ids=["new", "loaded"])
def test_row_keeps_its_values(row):
    # when
    state = row((1, UNSET))
    # then
    assert state.values == (1, UNSET)


@pytest.mark.parametrize("row", [NewRow, LoadedRow], ids=["new", "loaded"])
def test_row_values_cannot_be_assigned(row):
    # given
    state = row((1,))
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        state.values = (2,)


@pytest.mark.parametrize("row", [NewRow, LoadedRow], ids=["new", "loaded"])
def test_row_is_slotted(row):
    # given
    state = row((1,))
    # when
    has_dict = hasattr(state, "__dict__")
    # then
    assert not has_dict


def test_new_row_and_loaded_row_with_the_same_values_are_not_equal():
    # when
    equal = NewRow((1,)) == LoadedRow((1,))
    # then
    assert not equal


def test_rows_with_unset_and_none_are_not_equal():
    # when
    equal = NewRow((UNSET,)) == NewRow((None,))
    # then
    assert not equal


def test_loaded_row_without_relations_has_an_empty_read_only_mapping():
    # given
    state = LoadedRow((1,))
    # when / then
    with pytest.raises(TypeError, match="does not support item assignment"):
        set_relation(state, "items", ())
    assert dict(state.relations) == {}


def test_loaded_row_keeps_its_own_copy_of_the_relations():
    # given
    relations: dict[str, object] = {"items": ()}
    state = LoadedRow((1,), relations)
    # when
    relations["user"] = None
    # then
    assert dict(state.relations) == {"items": ()}
