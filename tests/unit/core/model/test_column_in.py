"""``Column.in_(value, *values)``: membership in the values given (#9 part D, design 8.2).

``in_`` builds ``InValues(ref, (Param(v), ...))`` in the order given and never splits a string
(``in_("abc")`` is one value); an empty unpacking ``in_(*[])`` is ``InValues(ref, ())``, a
predicate that is always false. It stays allowed on enum columns. Each value goes through the
run-time value check. Rejected with a ``UsageError`` naming the root owner (``entity``) and the
dotted field path (``field``): ``None`` among the values (nullable or not), a value that is not a
``T``, a predicate as a value, a whole embedded value and a field of a ``@value`` / ``@event``.

Order: the kind rules first (also with no values), then ``None`` and a predicate, value by value,
then the column type (also with no values) and the type of each value. ``None`` says the column
takes no ``None``, after the column type: a nullable column of a type with no column type says
Phase 1a has no column type (with the type mapping's hint), never ``is_null()``; on another
nullable column the hint names ``is_null()``, on a non-null one it says
the column is never NULL and gives no null-test advice.
"""

from decimal import Decimal

import pytest

from platina import UsageError
from platina.core.expr.nodes import InValues, Param
from platina.core.expr.pred import build_pred
from platina.core.expr.refs import ColumnRef
from tests.support.comparisons import Color, Sheet, Stamp, Stamped, Tone, sample_predicate
from tests.support.fields import Money
from tests.support.mapping import GENERIC_HINT, NON_TEXT_ENUM_HINT
from tests.support.operations import untyped


def test_column_in_builds_in_values_in_the_order_given():
    # when
    pred = Sheet.name.in_("b", "a", "c")
    # then
    assert pred == build_pred(
        InValues(ColumnRef(Sheet, "name"), (Param("b"), Param("a"), Param("c")))
    )


def test_column_in_with_one_string_keeps_it_one_value():
    # when
    pred = Sheet.name.in_("abc")
    # then
    assert pred == build_pred(InValues(ColumnRef(Sheet, "name"), (Param("abc"),)))


def test_column_in_with_an_empty_unpacking_builds_in_values_with_no_values():
    # given
    names: list[str] = []
    # when
    pred = untyped(Sheet.name).in_(*names)
    # then
    assert pred == build_pred(InValues(ColumnRef(Sheet, "name"), ()))


def test_column_in_with_an_unpacked_list_builds_in_values_of_its_items():
    # given
    names = ["x", "y"]
    # when
    pred = Sheet.name.in_(*names)
    # then
    assert pred == build_pred(InValues(ColumnRef(Sheet, "name"), (Param("x"), Param("y"))))


@pytest.mark.parametrize(
    ("column", "values", "name"),
    [
        (Sheet.color, (Color.RED, Color.BLUE), "color"),
        (Sheet.tone, (Tone.SOFT, Tone.LOUD), "tone"),
        (Sheet.maybe_count, (1, 2), "maybe_count"),
    ],
    ids=["enum", "str-enum", "nullable"],
)
def test_column_in_on_enum_and_nullable_columns_builds_in_values(column, values, name):
    # when
    pred = column.in_(*values)
    # then
    assert pred.node == InValues(ColumnRef(Sheet, name), tuple(map(Param, values)))


def test_column_in_through_a_path_builds_in_values_on_the_nested_ref():
    # given
    path = Sheet.total.path(Money.amount)
    # when
    pred = path.in_(Decimal(1))
    # then
    assert pred.node == InValues(
        ColumnRef(Sheet, "total", ColumnRef(Money, "amount")), (Param(Decimal(1)),)
    )


@pytest.mark.parametrize(
    ("column", "values", "name"),
    [
        (Sheet.maybe_count, (None,), "maybe_count"),
        (Sheet.maybe_count, (1, None), "maybe_count"),
        (Sheet.count, (None,), "count"),
    ],
    ids=["nullable-only-none", "nullable-none-among", "non-null"],
)
def test_column_in_with_none_among_the_values_raises_usage_error_naming_the_field(
    column, values, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(column).in_(*values)
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


@pytest.mark.parametrize(
    ("column", "values", "name"),
    [
        (Sheet.count, (1, "2"), "count"),
        (Sheet.count, (True,), "count"),
        (Sheet.amount, (Decimal(1), 1), "amount"),
        (Sheet.color, (Color.RED, "red"), "color"),
    ],
    ids=["str-among-ints", "bool-on-int", "int-on-decimal", "raw-enum-value"],
)
def test_column_in_with_a_value_that_is_not_a_t_raises_usage_error_naming_the_field(
    column, values, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(column).in_(*values)
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


def test_column_in_with_a_predicate_value_raises_usage_error_naming_the_field():
    # given
    predicate = Sheet.count == 1
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Sheet.active).in_(predicate)
    assert (raised.value.entity, raised.value.field) == (Sheet, "active")


def test_column_in_on_an_embedded_value_raises_usage_error_naming_the_path():
    # when / then
    with pytest.raises(UsageError) as raised:
        Sheet.total.in_(Money(amount=Decimal(1)))
    assert (raised.value.entity, raised.value.field, "path(" in str(raised.value.hint)) == (
        Sheet,
        "total",
        True,
    )


@pytest.mark.parametrize(
    ("column", "owner"), [(Stamp.amount, Stamp), (Stamped.amount, Stamped)], ids=["value", "event"]
)
def test_column_in_on_a_field_of_a_value_or_event_reports_not_an_entity(column, owner):
    # when / then
    with pytest.raises(UsageError, match="not an entity") as raised:
        column.in_(Decimal(1))
    assert (raised.value.entity, raised.value.field) == (owner, "amount")


@pytest.mark.parametrize("column", [Sheet.maybe_count, Sheet.count], ids=["nullable", "non-null"])
def test_column_in_with_none_says_it_takes_no_none(column):
    # when / then
    with pytest.raises(UsageError, match="takes no None"):
        untyped(column).in_(None)


def test_column_in_with_none_on_a_nullable_column_hint_names_is_null():
    # when / then
    with pytest.raises(UsageError) as raised:
        Sheet.maybe_count.in_(None)
    assert "Sheet.maybe_count.is_null()" in str(raised.value.hint)


def test_column_in_with_none_on_a_non_null_column_hint_says_never_null_without_null_advice():
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Sheet.count).in_(None)
    assert ("never NULL" in str(raised.value.hint), "null()" in str(raised.value.hint)) == (
        True,
        False,
    )


def test_column_in_reports_a_later_none_before_an_earlier_value_of_the_wrong_type():
    # when / then
    with pytest.raises(UsageError, match="takes no None"):
        untyped(Sheet.count).in_("x", None)


def test_column_in_reports_a_later_predicate_before_an_earlier_value_of_the_wrong_type():
    # given
    predicate = sample_predicate("value")
    # when / then
    with pytest.raises(UsageError, match="takes values, not Pred"):
        untyped(Sheet.count).in_("x", predicate)


def test_column_in_without_a_column_type_reports_a_predicate_value_first():
    # given
    predicate = sample_predicate("value")
    # when / then
    with pytest.raises(UsageError, match="takes values") as raised:
        untyped(Sheet.kind).in_(predicate)
    assert (raised.value.entity, raised.value.field) == (Sheet, "kind")


@pytest.mark.parametrize(
    ("column", "owner", "fragment"),
    [
        (Sheet.total, Sheet, "whole embedded value"),
        (Stamp.amount, Stamp, "not an entity"),
        (Stamped.amount, Stamped, "not an entity"),
    ],
    ids=["embedded", "value-field", "event-field"],
)
def test_column_in_with_no_values_applies_the_kind_rules(column, owner, fragment):
    # given
    nothing: list[object] = []
    # when / then
    with pytest.raises(UsageError, match=fragment) as raised:
        untyped(column).in_(*nothing)
    assert raised.value.entity is owner


def test_column_in_with_no_values_on_a_column_without_a_column_type_raises_usage_error():
    # given
    nothing: list[object] = []
    # when / then
    with pytest.raises(UsageError, match="Phase 1a has no column type") as raised:
        untyped(Sheet.anything).in_(*nothing)
    assert (raised.value.entity, raised.value.field) == (Sheet, "anything")


@pytest.mark.parametrize(
    ("column", "name", "hint"),
    [
        (Sheet.maybe_level, "maybe_level", NON_TEXT_ENUM_HINT),
        (Sheet.maybe_hollow, "maybe_hollow", GENERIC_HINT),
        (Sheet.maybe_anything, "maybe_anything", GENERIC_HINT),
    ],
    ids=["int-enum", "enum-without-members", "object"],
)
def test_column_in_none_on_a_nullable_column_without_a_column_type_says_no_column_type(
    column, name, hint
):
    # when / then
    with pytest.raises(UsageError, match="Phase 1a has no column type") as raised:
        untyped(column).in_(None)
    assert (raised.value.entity, raised.value.field, raised.value.hint) == (Sheet, name, hint)
