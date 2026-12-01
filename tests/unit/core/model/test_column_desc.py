"""``Column.desc()`` builds an ``Ordering`` (#9 part E3, maintainer 2026-12-01).

``Sheet.count.desc()`` is an ``Ordering`` whose ``ref`` is the column's ``ColumnRef`` (with
``part`` for a path) and whose ``descending`` is ``True``. Any column with a column type takes
it: nullable, ``bool``, an enum, a key, a path. The run-time rules are the comparisons', in the
same order - first the kind, then the column type - with the operation label
``<Owner>.<path>.desc()``: a field of a ``@value`` or an ``@event`` is a ``UsageError`` that
"orders a field of" it, with the comparisons' hint; a whole embedded value is one that "orders a
whole embedded value", whose hint orders a part through its path (``.path(...).desc()``); then a
column of a type with no column type (``bytes``, ``object``, an ``IntEnum``) is a ``UsageError``
with the type mapping's hint. Comparisons keep their verb "compares"
(``test_comparisons*.py``).
Unlike ordering comparisons, an enum column is not rejected: ``desc()`` compares no values.
"""

import pytest

from platina import UsageError
from platina.core.expr.ordering import Ordering, build_ordering
from platina.core.model.fields import column_ref
from platina.core.model.messages import compared_record_hint
from platina.core.schema.mapping import no_column_type_hint
from tests.support.comparisons import Level, Sheet, Stamp, Stamped, Switch
from tests.support.constraints import Blob
from tests.support.fields import Money

ALLOWED = pytest.mark.parametrize(
    "column",
    [
        Sheet.count,
        Sheet.maybe_count,
        Sheet.active,
        Sheet.name,
        Sheet.at,
        Sheet.tone,
        Sheet.color,
        Sheet.id,
        Sheet.ledger_id,
        Sheet.maybe_ledger_id,
        Sheet.total.path(Money.amount),
        Sheet.total.path(Money.currency),
        Sheet.switch.path(Switch.label),
    ],
    ids=[
        "int",
        "nullable",
        "bool",
        "str",
        "datetime",
        "str-enum",
        "enum-of-str-values",
        "key",
        "fk",
        "nullable-fk",
        "path",
        "path-to-a-defaulted-field",
        "nullable-path",
    ],
)


@ALLOWED
def test_column_desc_returns_an_ordering(column):
    # when
    ordering = column.desc()
    # then
    assert type(ordering) is Ordering


@ALLOWED
def test_column_desc_holds_the_columns_ref_in_descending_order(column):
    # when
    ordering = column.desc()
    # then
    assert ordering == build_ordering(column_ref(column), True)


# --------------------------------------------------------------------------- the kind


@pytest.mark.parametrize(
    ("column", "owner"),
    [(Stamp.amount, Stamp), (Stamped.amount, Stamped), (Money.amount, Money)],
    ids=["value-field", "event-field", "shared-value-field"],
)
def test_desc_on_a_field_of_a_value_or_event_raises_usage_error_naming_the_field(column, owner):
    # when / then
    with pytest.raises(UsageError, match="not an entity") as raised:
        column.desc()
    assert (raised.value.entity, raised.value.field) == (owner, "amount")


@pytest.mark.parametrize(
    ("column", "owner"),
    [(Stamp.amount, "Stamp"), (Stamped.amount, "Stamped")],
    ids=["value-field", "event-field"],
)
def test_desc_on_a_field_of_a_value_or_event_says_it_orders_the_field(column, owner):
    # when / then
    with pytest.raises(UsageError) as raised:
        column.desc()
    assert f".desc() orders a field of {owner}, which is not an entity" in raised.value.args[0]


def test_desc_on_a_field_of_a_value_labels_the_operation():
    # when / then
    with pytest.raises(UsageError) as raised:
        Stamp.amount.desc()
    assert str(raised.value.args[0]).startswith("Stamp.amount.desc() ")


@pytest.mark.parametrize(
    ("column", "kind", "owner"),
    [(Stamp.amount, "value", "Stamp"), (Stamped.amount, "event", "Stamped")],
    ids=["value-field", "event-field"],
)
def test_desc_on_a_field_of_a_value_or_event_has_the_comparisons_hint(column, kind, owner):
    # when / then
    with pytest.raises(UsageError) as raised:
        column.desc()
    assert raised.value.hint == compared_record_hint(kind, owner)


def test_desc_on_a_value_field_without_a_column_type_says_it_is_not_an_entity():
    """The kind comes before the column type: ``Blob.data`` is ``Col[bytes]`` on a ``@value``."""
    # when / then
    with pytest.raises(UsageError, match="not an entity") as raised:
        Blob.data.desc()
    assert (raised.value.entity, raised.value.field) == (Blob, "data")


def test_desc_on_a_whole_embedded_value_raises_usage_error_naming_the_field():
    # when / then
    with pytest.raises(UsageError, match="whole embedded value") as raised:
        Sheet.total.desc()
    assert (raised.value.entity, raised.value.field) == (Sheet, "total")


def test_desc_on_a_whole_embedded_value_says_it_orders_the_whole_value():
    # when / then
    with pytest.raises(UsageError) as raised:
        Sheet.total.desc()
    assert raised.value.args[0] == ("Sheet.total.desc() orders a whole embedded value, Sheet.total")


def test_desc_on_a_whole_embedded_value_hint_orders_a_part_through_its_path():
    # when / then
    with pytest.raises(UsageError) as raised:
        Sheet.total.desc()
    assert raised.value.hint == (
        "order a part through its path: `Order.total.path(Money.amount).desc()`"
    )


def test_desc_on_a_whole_embedded_value_labels_the_operation():
    # when / then
    with pytest.raises(UsageError) as raised:
        Sheet.total.desc()
    assert str(raised.value.args[0]).startswith("Sheet.total.desc() ")


# --------------------------------------------------------------------------- the column type

NO_COLUMN_TYPE = pytest.mark.parametrize(
    ("column", "name", "declared"),
    [
        (Sheet.blob, "blob", bytes),
        (Sheet.maybe_blob, "maybe_blob", bytes),
        (Sheet.anything, "anything", object),
        (Sheet.level, "level", Level),
    ],
    ids=["bytes", "nullable-bytes", "object", "int-enum"],
)


@NO_COLUMN_TYPE
def test_desc_on_a_column_without_a_column_type_raises_usage_error_naming_the_field(
    column, name, declared
):
    # when / then
    with pytest.raises(UsageError, match="Phase 1a has no column type") as raised:
        column.desc()
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


@NO_COLUMN_TYPE
def test_desc_on_a_column_without_a_column_type_has_the_type_mappings_hint(column, name, declared):
    # when / then
    with pytest.raises(UsageError) as raised:
        column.desc()
    assert raised.value.hint == no_column_type_hint(declared)


def test_desc_on_a_column_without_a_column_type_labels_the_operation():
    # when / then
    with pytest.raises(UsageError) as raised:
        Sheet.blob.desc()
    assert raised.value.args[0] == "Sheet.blob.desc(): Phase 1a has no column type for bytes"
