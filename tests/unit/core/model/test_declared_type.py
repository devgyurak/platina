"""``declared_type``: the lazy resolution of one field's annotation at an operator (#9 part B1).

Called with the column's ``ColumnRef`` (``column_ref``): the ``Column`` adapter ``value_type`` of
``platina.core.model.fields`` is gone with #9 part E1.

The operator reads only that field's annotation, with ``annotationlib`` in ``FORWARDREF`` format
(design 8.2, maintainer 2026-11-30). A missing name inside the value type keeps the field
defined; a missing value type itself is a ``UsageError`` at once, never deferred to seal. The
shapes Python 3.14 returns are the ones measured in docs/spikes/0009-inline-library-parity.md.
A path column (#9 part C1) resolves to the type of the embedded field it ends in.
"""

from decimal import Decimal
from typing import ForwardRef, Union, get_args, get_origin

import pytest

from platina import UsageError
from platina.core.model.checks import declared_type
from platina.core.model.fields import column_ref
from platina.core.schema.types import Id
from tests.support.entities import Order
from tests.support.fields import (
    Money,
    declare_box,
    declare_box_with_other,
    declare_entity_box,
    new_class,
)
from tests.support.operations import declare_holder_of_undefined_part

OPERATION = "Box.inner >= ..."


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [("int", int), ("Decimal | None", Decimal | None)],
    ids=["plain", "nullable"],
)
def test_declared_type_of_defined_type_returns_it(annotation, expected):
    # given
    box = declare_box(annotation).get("Box")
    # when
    resolved = declared_type(column_ref(box.inner), operation=OPERATION)
    # then
    assert resolved == expected


def test_declared_type_with_undefined_id_argument_keeps_id():
    # given: User is never defined
    box = declare_box("Id[User]").get("Box")
    # when
    resolved = declared_type(column_ref(box.inner), operation=OPERATION)
    # then
    assert get_origin(resolved) is Id


def test_declared_type_with_undefined_id_argument_holds_a_forward_ref():
    # given
    box = declare_box("Id[User]").get("Box")
    # when
    resolved = declared_type(column_ref(box.inner), operation=OPERATION)
    # then
    assert get_args(resolved)[0].__forward_arg__ == "User"


def test_declared_type_of_nullable_id_with_undefined_argument_stays_a_union():
    # given
    box = declare_box("Id[User] | None").get("Box")
    # when
    resolved = declared_type(column_ref(box.inner), operation=OPERATION)
    # then
    assert get_origin(resolved) is Union


def test_declared_type_of_nullable_id_with_undefined_argument_keeps_id_member():
    # given
    box = declare_box("Id[User] | None").get("Box")
    # when
    resolved = declared_type(column_ref(box.inner), operation=OPERATION)
    # then
    assert get_origin(get_args(resolved)[0]) is Id


def test_declared_type_of_nullable_id_with_undefined_argument_holds_a_forward_ref():
    # given
    box = declare_box("Id[User] | None").get("Box")
    # when
    resolved = declared_type(column_ref(box.inner), operation=OPERATION)
    # then
    assert isinstance(get_args(get_args(resolved)[0])[0], ForwardRef)


def test_declared_type_of_undefined_value_type_raises_usage_error_naming_the_field():
    # given: FORWARDREF gives Col[ForwardRef('Later | None')]
    box = declare_box("Later | None").get("Box")
    # when / then
    with pytest.raises(UsageError) as raised:
        declared_type(column_ref(box.inner), operation=OPERATION)
    assert (raised.value.entity, raised.value.field) == (box, "inner")


def test_declared_type_of_undefined_value_type_message_names_the_annotation():
    # given
    box = declare_box("Later | None").get("Box")
    # when / then
    with pytest.raises(UsageError) as raised:
        declared_type(column_ref(box.inner), operation=OPERATION)
    assert "Col[Later | None]" in str(raised.value)


def test_declared_type_of_undefined_value_type_message_names_the_operation():
    # given
    box = declare_box("Later | None").get("Box")
    # when / then
    with pytest.raises(UsageError) as raised:
        declared_type(column_ref(box.inner), operation=OPERATION)
    assert OPERATION in str(raised.value)


@pytest.mark.parametrize(
    "annotation",
    ["typing.Optional[Later]", "typing.Union[Later, int]", "Annotated[Later, 1]"],
    ids=["optional", "union", "annotated"],
)
def test_declared_type_with_undefined_member_raises_usage_error(annotation):
    # given: FORWARDREF evaluates the wrapper and holds Later as a ForwardRef member
    box = declare_box(annotation).get("Box")
    # when / then
    with pytest.raises(UsageError) as raised:
        declared_type(column_ref(box.inner), operation=OPERATION)
    assert (raised.value.entity, raised.value.field) == (box, "inner")


def test_declared_type_ignores_another_field_with_an_undefined_type():
    # given: Box.other is Col[Later], and Later is never defined
    box = declare_box_with_other("Later").get("Box")
    # when
    resolved = declared_type(column_ref(box.inner), operation=OPERATION)
    # then
    assert resolved is int


@pytest.mark.parametrize(
    "phrase",
    ["define", "lambda", "Check", "Index", "@invariant(fields=...)"],
)
def test_declared_type_of_undefined_value_type_hint_names_both_fixes(phrase):
    # given
    box = declare_box("Later | None").get("Box")
    # when / then
    with pytest.raises(UsageError) as raised:
        declared_type(column_ref(box.inner), operation=OPERATION)
    assert phrase in str(raised.value.hint)


def test_declared_type_failure_is_not_cached():
    # given: the first resolution fails, then Later is defined
    fresh = declare_box("Later | None")
    box = fresh.get("Box")
    with pytest.raises(UsageError):
        declared_type(column_ref(box.inner), operation=OPERATION)
    later = new_class("Later")
    fresh.define("Later", later)
    # when
    resolved = declared_type(column_ref(box.inner), operation=OPERATION)
    # then
    assert resolved == later | None


def test_declared_type_of_an_entity_field_returns_it():
    # given: the owner is an Entity subclass (#9 part B2), not a @value
    box = declare_entity_box("Decimal | None").get("Box")
    # when
    resolved = declared_type(column_ref(box.inner), operation=OPERATION)
    # then
    assert resolved == Decimal | None


def test_declared_type_of_a_path_returns_the_type_of_the_embedded_field():
    # given: Order.total is Col[Money], Money.amount is Col[Decimal] (#9 part C1)
    path = Order.total.path(Money.amount)
    # when
    resolved = declared_type(column_ref(path), operation=OPERATION)
    # then
    assert resolved is Decimal


def test_declared_type_of_a_path_to_a_field_of_undefined_type_names_the_root_and_path():
    # given: Box.inner is Col[Later | None], and Later is never defined
    fresh = declare_holder_of_undefined_part()
    holder, box = fresh.get("Holder"), fresh.get("Box")
    # when / then
    with pytest.raises(UsageError) as raised:
        declared_type(column_ref(holder.box.path(box.inner)), operation=OPERATION)
    assert (raised.value.entity, raised.value.field) == (holder, "box.inner")
