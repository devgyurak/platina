"""A ``Column`` has no truth value and no hash (#9 part D, design 8.2).

``Column`` defines ``__eq__`` to build predicates and sets ``__hash__`` to ``None``, so a column
is unhashable at run time. Its ``__bool__`` raises ``UsageError`` for any column (``if
Sheet.active:``, ``not Sheet.active``, ``bool(Sheet.name)``, ``Sheet.active or x``) naming the
root owner and the dotted field path; the hint says to read the value from an instance to branch
on it, and for a ``bool`` column also that ``not Sheet.active`` is ``Sheet.active == False`` -
for a path, spelled as its class access (``Sheet.switch.path(Switch.on) == False``). A column is
a ``bool`` column when the type mapping says so, so a ``NewType`` of ``bool`` is one too.
"""

import pytest

from platina import Column, UsageError
from tests.support.comparisons import (
    Sheet,
    Switch,
    truth_by_and,
    truth_by_if,
    truth_by_not,
    truth_by_or,
)
from tests.support.fields import Money


def test_column_hash_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        hash(Sheet.count)


def test_column_class_sets_hash_to_none():
    # when
    declared = Column.__dict__["__hash__"]
    # then
    assert declared is None


@pytest.mark.parametrize(
    "use",
    [
        bool,
        truth_by_if,
        truth_by_not,
        lambda column: truth_by_or(column, 1),
        lambda column: truth_by_and(column, 1),
    ],
    ids=["bool", "if", "not", "or", "and"],
)
@pytest.mark.parametrize(
    ("column", "name"),
    [(Sheet.active, "active"), (Sheet.name, "name"), (Sheet.maybe_active, "maybe_active")],
    ids=["bool-column", "str-column", "nullable-bool-column"],
)
def test_column_truth_value_raises_usage_error_naming_the_field(use, column, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        use(column)
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


def test_path_column_truth_value_raises_usage_error_naming_the_dotted_field():
    # given
    path = Sheet.total.path(Money.amount)
    # when / then
    with pytest.raises(UsageError) as raised:
        bool(path)
    assert (raised.value.entity, raised.value.field) == (Sheet, "total.amount")


@pytest.mark.parametrize("fragment", ["Sheet.active == False", "Sheet.active == True"])
def test_bool_column_truth_value_hint_names_the_comparison_to_write(fragment):
    # when / then
    with pytest.raises(UsageError) as raised:
        truth_by_not(Sheet.active)
    assert fragment in str(raised.value.hint)


@pytest.mark.parametrize(
    ("column", "read"),
    [(Sheet.active, "sheet.active"), (Sheet.name, "sheet.name")],
    ids=["bool-column", "str-column"],
)
def test_column_truth_value_hint_says_to_read_the_value_from_an_instance(column, read):
    # when / then
    with pytest.raises(UsageError) as raised:
        truth_by_if(column)
    assert ("from an instance" in str(raised.value.hint), read in str(raised.value.hint)) == (
        True,
        True,
    )


def test_non_bool_column_truth_value_hint_does_not_suggest_comparing_with_false():
    # when / then
    with pytest.raises(UsageError) as raised:
        bool(Sheet.name)
    assert "== False" not in str(raised.value.hint)


def test_bool_path_column_truth_value_hint_spells_the_path_access():
    # given
    path = Sheet.switch.path(Switch.on)
    # when / then
    with pytest.raises(UsageError) as raised:
        bool(path)
    assert "`Sheet.switch.path(Switch.on) == False`" in str(raised.value.hint)


def test_new_type_of_bool_column_truth_value_hint_names_the_comparison_to_write():
    # given: Sheet.flag is Col[Flag], Flag = NewType("Flag", bool)
    column = Sheet.flag
    # when / then
    with pytest.raises(UsageError) as raised:
        truth_by_not(column)
    assert "`Sheet.flag == False`" in str(raised.value.hint)
