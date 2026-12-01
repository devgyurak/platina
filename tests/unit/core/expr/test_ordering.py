"""``Ordering[O]``: a column in descending order, as data (#9 part E3, maintainer 2026-12-01).

The same shape as ``Pred``: a frozen, slotted dataclass, equal and hashed structurally, with the
fields ``ref`` (a ``ColumnRef``, with ``part`` for a path) and ``descending``. It has no public
constructor - ``Ordering()`` / ``Ordering(x)`` raise ``TypeError`` (the checkers see
``__init__(self, never: Never, /)``) - and the core builds one with ``build_ordering(ref,
descending)``; ``dataclasses.replace`` and ``copy.replace`` of one raise ``TypeError`` too (both
type-check in mypy, ``dataclasses.replace`` in pyright: an accepted residual gap, design 8.2). It
is not an operand (``Expr``) and has no ``.desc()`` / ``.asc()``.
``build_ordering`` is not exported from ``platina`` (nor is ``Ordering``:
``tests/unit/test_public_names.py``).
"""

import copy
import dataclasses

import pytest

import platina
from platina.core.expr.operand import Expr
from platina.core.expr.ordering import Ordering, build_ordering
from platina.core.expr.refs import ColumnRef
from tests.support.comparisons import Sheet
from tests.support.fields import Money
from tests.support.operations import untyped
from tests.support.relations import field_names

REF = ColumnRef(Sheet, "count")
PATH = ColumnRef(Sheet, "total", ColumnRef(Money, "amount"))


def test_ordering_called_without_arguments_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        untyped(Ordering)()


def test_ordering_called_with_a_ref_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        untyped(Ordering)(REF)


def test_ordering_called_with_its_fields_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        untyped(Ordering)(REF, True)


def test_ordering_replaced_through_dataclasses_raises_type_error():
    # given
    ordering = build_ordering(REF, True)
    # when / then
    with pytest.raises(TypeError):
        dataclasses.replace(ordering, descending=False)


def test_ordering_replaced_through_copy_raises_type_error():
    # given
    ordering = build_ordering(REF, True)
    # when / then
    with pytest.raises(TypeError):
        copy.replace(untyped(ordering), descending=False)


@pytest.mark.parametrize("descending", [True, False], ids=["descending", "ascending"])
def test_build_ordering_returns_an_ordering_holding_the_ref_and_direction(descending):
    # when
    ordering = build_ordering(REF, descending)
    # then
    assert (type(ordering), ordering.ref, ordering.descending) == (Ordering, REF, descending)


def test_build_ordering_keeps_the_path_of_a_ref():
    # when
    ordering = build_ordering(PATH, True)
    # then
    assert ordering.ref == PATH


def test_ordering_has_the_dataclass_fields_ref_and_descending():
    # when
    names = field_names(Ordering)
    # then
    assert names == ("ref", "descending")


def test_ordering_declares_a_slot_per_field():
    # when
    slots = Ordering.__slots__
    # then
    assert slots == ("ref", "descending")


def test_ordering_is_frozen():
    # given
    ordering = build_ordering(REF, True)
    # when / then
    with pytest.raises(dataclasses.FrozenInstanceError):
        ordering.descending = False  # type: ignore[misc]


def test_ordering_of_equal_refs_and_direction_is_equal():
    # when
    left = build_ordering(REF, True)
    right = build_ordering(ColumnRef(Sheet, "count"), True)
    # then
    assert left == right


def test_ordering_of_equal_refs_and_direction_has_equal_hash():
    # when
    left = build_ordering(PATH, True)
    right = build_ordering(ColumnRef(Sheet, "total", ColumnRef(Money, "amount")), True)
    # then
    assert hash(left) == hash(right)


@pytest.mark.parametrize(
    "other",
    [ColumnRef(Sheet, "amount"), PATH],
    ids=["other-column", "path"],
)
def test_ordering_of_another_ref_is_not_equal(other):
    # given
    ordering = build_ordering(REF, True)
    # when
    different = build_ordering(other, True)
    # then
    assert ordering != different


def test_ordering_of_the_other_direction_is_not_equal():
    # given
    ordering = build_ordering(REF, True)
    # when
    different = build_ordering(REF, False)
    # then
    assert ordering != different


def test_ordering_is_not_an_operand():
    # when
    derived = issubclass(Ordering, Expr)
    # then
    assert not derived


@pytest.mark.parametrize("name", ["desc", "asc"])
def test_ordering_has_no_direction_method(name):
    # given
    ordering = build_ordering(REF, True)
    # when
    found = hasattr(ordering, name)
    # then
    assert not found


def test_build_ordering_is_not_exported_from_platina():
    # when
    exported = vars(platina)
    # then
    assert "build_ordering" not in exported
