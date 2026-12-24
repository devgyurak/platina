"""``Column``'s six comparison operators build a ``Pred`` (#9 part D, design 8.2).

A value form ``Sheet.count < 1`` is ``Compare("lt", ref, Param(1))``; a reflected one
(``5 < Sheet.count``, which Python runs as ``Sheet.count.__gt__(5)``) is stored as that call:
``Compare("gt", ref, Param(5))``. ``!=`` builds its own ``Compare("ne", ...)``. A column against a
column is ``Compare(op, left_ref, right_ref)`` when both declared types have the same run-time
class (nullability may differ, no promotion; two ``Id`` columns of different entities are both
``UUID``, an accepted residual gap); a column whose declared type Phase 1a has no column type for
is rejected on either side (an enum with a member value that is not a ``str`` among them, #9 part
E1). A path into an embedded value compares like any column.

Rejected with a ``UsageError`` naming the root owner (``entity``) and the dotted field path
(``field``) - for a field of a ``@value`` / ``@event`` on the right, that field's owner (the
cause; maintainer, 2026-12-01) - in this order: (1) a field of a ``@value`` / ``@event``, any comparison on a whole
embedded value (either side), ordering on an enum column (either side, also behind a ``NewType``
of an enum); (2) ``None`` - on a column of a type with no column type every operator says
Phase 1a has no column type, with the type mapping's hint, before any null-test advice; on a
nullable column ``==`` / ``!=`` name ``is_null()`` / ``is_not_null()`` and an ordering says it is
never true in SQL, on a non-null column every operator says the column is never NULL and gives no
null-test advice; (3) a predicate as the operand, before the value type; (4) a value that is not a
``T`` (``test_column_values.py``). A field of a ``@value`` / ``@event`` on the right of a
column-against-column comparison names that field's owner; which side any other
column-against-column rejection names is pinned only when both sides are of one entity; for an
enum whose values are not ``str`` it is the enum side, with the type mapping's hint. A hint
that names a path spells its class access (``Sheet.switch.path(Switch.label).is_null()``).
"""

from decimal import Decimal

import pytest

from platina import UsageError, server_now
from platina.core.expr.nodes import Compare, Param
from platina.core.expr.pred import Pred, build_pred
from platina.core.expr.refs import ColumnRef
from platina.core.model.fields import column_ref
from tests.support.comparisons import (
    Color,
    Ledger,
    Sheet,
    Stamp,
    Stamped,
    Switch,
    Tone,
    compare,
)
from tests.support.entities import Order
from tests.support.fields import Money
from tests.support.mapping import GENERIC_HINT, NON_TEXT_ENUM_HINT
from tests.support.operations import declare_holder_of_undefined_part

OPS = ["eq", "ne", "lt", "le", "gt", "ge"]
ORDERINGS = ["lt", "le", "gt", "ge"]


@pytest.mark.parametrize("op", OPS)
def test_column_compared_with_a_value_builds_a_compare_node_with_a_param(op):
    # when
    pred = compare(op, Sheet.count, 1)
    # then
    assert pred == build_pred(Compare(op, ColumnRef(Sheet, "count"), Param(1)))


@pytest.mark.parametrize("op", OPS)
def test_column_compared_with_a_value_returns_a_pred(op):
    # when
    pred = compare(op, Sheet.count, 1)
    # then
    assert type(pred) is Pred


@pytest.mark.parametrize(
    ("op", "stored"),
    [("eq", "eq"), ("ne", "ne"), ("lt", "gt"), ("le", "ge"), ("gt", "lt"), ("ge", "le")],
)
def test_value_compared_with_a_column_is_stored_as_the_reflected_call(op, stored):
    # when
    pred = compare(op, 5, Sheet.count)
    # then
    assert pred == build_pred(Compare(stored, ColumnRef(Sheet, "count"), Param(5)))


def test_column_not_equal_builds_a_ne_compare_not_a_negated_eq():
    # when
    pred = Sheet.count != 1
    # then
    assert pred.node == Compare("ne", ColumnRef(Sheet, "count"), Param(1))


@pytest.mark.parametrize("op", OPS)
def test_column_compared_with_a_column_builds_a_compare_node_of_both_refs(op):
    # when
    pred = compare(op, Sheet.count, Ledger.count)
    # then
    assert pred == build_pred(Compare(op, ColumnRef(Sheet, "count"), ColumnRef(Ledger, "count")))


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (Sheet.count, Sheet.maybe_count),
        (Sheet.maybe_count, Sheet.count),
        (Sheet.score, Sheet.count),
        (Sheet.tagged, Ledger.count),
        (Sheet.aliased, Ledger.amount),
        (Sheet.maybe_aliased, Ledger.count),
        (Sheet.ledger_id, Ledger.id),
        (Sheet.maybe_ledger_id, Ledger.id),
        (Sheet.ledger_id, Sheet.id),
        (Sheet.color, Ledger.color),
        (Sheet.total.path(Money.amount), Ledger.amount),
    ],
    ids=[
        "nullable-right",
        "nullable-left",
        "new-type-of-int",
        "annotated",
        "type-alias",
        "nullable-alias",
        "id-fk-and-key",
        "nullable-id",
        "ids-of-different-entities",
        "same-enum",
        "path",
    ],
)
def test_column_equal_to_a_column_of_the_same_runtime_class_builds_a_compare(left, right):
    # when
    pred = left == right
    # then
    assert pred == build_pred(Compare("eq", column_ref(left), column_ref(right)))


@pytest.mark.parametrize(
    ("op", "left", "right"),
    [
        ("eq", Sheet.count, Sheet.ratio),
        ("eq", Sheet.count, Sheet.amount),
        ("eq", Sheet.day, Sheet.at),
        ("eq", Sheet.name, Sheet.tone),
        ("eq", Sheet.count, Sheet.active),
        ("eq", Sheet.color, Sheet.maybe_name),
    ],
    ids=[
        "int-float",
        "int-decimal",
        "date-datetime",
        "str-str-enum",
        "int-bool",
        "enum-str",
    ],
)
def test_column_compared_with_a_column_of_another_runtime_class_of_one_entity_names_it(
    op, left, right
):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, left, right)
    assert raised.value.entity is Sheet


@pytest.mark.parametrize(
    ("op", "left", "right"),
    [("lt", Sheet.count, Ledger.ratio), ("ge", Sheet.ratio, Ledger.amount)],
    ids=["int-float-ordering", "float-decimal"],
)
def test_column_compared_with_a_column_of_another_runtime_class_of_another_entity_raises(
    op, left, right
):
    # when / then
    with pytest.raises(UsageError):
        compare(op, left, right)


@pytest.mark.parametrize("op", ["eq", "lt"])
def test_column_compared_with_a_column_without_a_column_type_raises_usage_error(op):
    # when / then
    with pytest.raises(UsageError, match="Phase 1a has no column type") as raised:
        compare(op, Sheet.kind, Sheet.kind)
    assert (raised.value.entity, raised.value.field) == (Sheet, "kind")


NON_TEXT_ENUM_PAIRS = pytest.mark.parametrize(
    ("left", "right", "name"),
    [
        (Sheet.count, Sheet.level, "level"),
        (Sheet.level, Sheet.count, "level"),
        (Sheet.count, Sheet.rank, "rank"),
        (Sheet.rank, Sheet.count, "rank"),
    ],
    ids=["int-enum-right", "int-enum-left", "int-valued-enum-right", "int-valued-enum-left"],
)


@NON_TEXT_ENUM_PAIRS
def test_column_compared_with_an_enum_column_whose_values_are_not_str_raises_usage_error(
    left, right, name
):
    # when / then
    with pytest.raises(UsageError, match="Phase 1a has no column type"):
        compare("eq", left, right)


@NON_TEXT_ENUM_PAIRS
def test_column_compared_with_an_enum_column_whose_values_are_not_str_names_the_enum_side(
    left, right, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare("eq", left, right)
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


@NON_TEXT_ENUM_PAIRS
def test_column_compared_with_an_enum_column_whose_values_are_not_str_hint_says_to_use_a_str_enum(
    left, right, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare("eq", left, right)
    assert raised.value.hint == NON_TEXT_ENUM_HINT


def test_path_compared_with_a_value_builds_a_compare_on_the_nested_ref():
    # given
    path = Sheet.total.path(Money.amount)
    # when
    pred = path >= Decimal(0)
    # then
    assert pred == build_pred(
        Compare("ge", ColumnRef(Sheet, "total", ColumnRef(Money, "amount")), Param(Decimal(0)))
    )


@pytest.mark.parametrize(
    ("column", "member"),
    [(Sheet.color, Color.RED), (Sheet.tone, Tone.SOFT)],
    ids=["enum", "str-enum"],
)
@pytest.mark.parametrize("op", ["eq", "ne"])
def test_enum_column_equality_builds_a_compare(op, column, member):
    # when
    pred = compare(op, column, member)
    # then
    assert pred == build_pred(Compare(op, column_ref(column), Param(member)))


@pytest.mark.parametrize(
    ("column", "member", "name"),
    [
        (Sheet.color, Color.RED, "color"),
        (Sheet.maybe_color, Color.RED, "maybe_color"),
        (Sheet.tone, Tone.SOFT, "tone"),
        (Sheet.color_n, Color.RED, "color_n"),
    ],
    ids=["enum", "nullable-enum", "str-enum", "new-type-of-enum"],
)
@pytest.mark.parametrize("op", ORDERINGS)
def test_enum_column_ordering_raises_usage_error_naming_the_field(op, column, member, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, column, member)
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


@pytest.mark.parametrize(
    ("column", "member"),
    [(Sheet.color, Color.RED), (Sheet.tone, Tone.SOFT)],
    ids=["enum", "str-enum"],
)
def test_enum_column_ordering_message_says_it_orders_an_enum_column(column, member):
    # when / then
    with pytest.raises(UsageError, match="orders an enum column"):
        compare("ge", column, member)


@pytest.mark.parametrize(
    ("left", "right"),
    [(Sheet.color_n, Color.RED), (Sheet.color_n, Sheet.count), (Sheet.count, Sheet.color_n)],
    ids=["against-a-value", "left-of-an-int-column", "right-of-an-int-column"],
)
def test_enum_column_ordering_behind_a_new_type_says_it_orders_an_enum_column(left, right):
    """``ColorN = NewType("ColorN", Color)``: ordering ``Col[ColorN]`` is ordering an enum (the
    type checkers reject these, so ``compare`` erases the types)."""
    # when / then
    with pytest.raises(UsageError, match="orders an enum column"):
        compare("lt", left, right)


@pytest.mark.parametrize(
    ("left", "right"),
    [(Sheet.color, Ledger.color), (Sheet.name, Sheet.tone), (Sheet.tone, Sheet.name)],
    ids=["enum-both-sides", "str-enum-right", "str-enum-left"],
)
def test_ordering_a_column_against_an_enum_column_raises_usage_error_on_either_side(left, right):
    # when / then
    with pytest.raises(UsageError, match="orders an enum column"):
        compare("lt", left, right)


@pytest.mark.parametrize("op", OPS)
def test_embedded_column_compared_with_a_value_raises_usage_error_naming_the_field(op):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, Sheet.total, Money(amount=Decimal(1)))
    assert (raised.value.entity, raised.value.field) == (Sheet, "total")


def test_embedded_column_comparison_hint_names_the_path():
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.total == Money(amount=Decimal(1))
    assert "path(" in str(raised.value.hint)


@pytest.mark.parametrize(
    ("left", "right"),
    [(Sheet.total, Ledger.total), (Sheet.amount, Ledger.total), (Ledger.total, Sheet.amount)],
    ids=["both-embedded", "embedded-right", "embedded-left"],
)
@pytest.mark.parametrize("op", ["eq", "lt"])
def test_column_compared_with_an_embedded_column_raises_usage_error_on_either_side(op, left, right):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, left, right)
    assert "path(" in str(raised.value.hint)


@pytest.mark.parametrize(
    ("column", "owner"),
    [(Stamp.amount, Stamp), (Stamped.amount, Stamped), (Money.amount, Money)],
    ids=["value-field", "event-field", "shared-value-field"],
)
@pytest.mark.parametrize("op", OPS)
def test_comparison_on_a_field_of_a_value_or_event_raises_usage_error_naming_the_field(
    op, column, owner
):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, column, Decimal(1))
    assert (raised.value.entity, raised.value.field) == (owner, "amount")


@pytest.mark.parametrize(
    ("left", "right", "owner"),
    [(Sheet.amount, Stamp.amount, Stamp), (Ledger.amount, Stamped.amount, Stamped)],
    ids=["value-field", "event-field"],
)
@pytest.mark.parametrize("op", OPS)
def test_column_compared_with_a_field_of_a_value_or_event_names_the_right_side_owner(
    op, left, right, owner
):
    # when / then
    with pytest.raises(UsageError, match="not an entity") as raised:
        compare(op, left, right)
    assert (raised.value.entity, raised.value.field) == (owner, "amount")


def test_comparison_on_a_field_of_a_value_message_says_it_is_not_an_entity():
    # when / then
    with pytest.raises(UsageError, match="not an entity"):
        _ = Stamp.amount >= Decimal(1)


def test_comparison_on_a_field_of_a_value_says_it_compares_the_field():
    """``.desc()`` shares this rule and says "orders" instead (``test_column_desc.py``)."""
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Stamp.amount >= Decimal(1)
    assert "compares a field of Stamp, which is not an entity" in raised.value.args[0]


def test_comparison_on_a_whole_embedded_value_says_it_compares_it():
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.total == Money(amount=Decimal(1))
    assert "compares a whole embedded value, Sheet.total" in raised.value.args[0]


def test_comparison_on_a_whole_embedded_value_hint_compares_a_part_through_its_path():
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.total == Money(amount=Decimal(1))
    assert raised.value.hint == (
        "compare a part through its path: `Order.total.path(Money.amount) >= Decimal(0)`"
    )


@pytest.mark.parametrize(
    ("op", "advice"), [("eq", "is_null()"), ("ne", "is_not_null()")], ids=["eq", "ne"]
)
def test_nullable_column_compared_with_none_raises_usage_error_naming_the_null_test(op, advice):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, Sheet.maybe_count, None)
    assert advice in str(raised.value)


@pytest.mark.parametrize("op", ["eq", "ne"])
def test_nullable_column_compared_with_none_names_the_field(op):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, Sheet.maybe_count, None)
    assert (raised.value.entity, raised.value.field) == (Sheet, "maybe_count")


@pytest.mark.parametrize("op", ["eq", "ne"])
def test_none_compared_with_a_nullable_column_raises_usage_error_naming_is_null(op):
    """``None == col`` is Python's call of the column's reflected ``__eq__``."""
    # when / then
    with pytest.raises(UsageError, match=r"is_(not_)?null\(\)"):
        compare(op, None, Sheet.maybe_count)


@pytest.mark.parametrize("op", ["eq", "ne"])
def test_non_null_column_compared_with_none_says_it_is_never_null(op):
    # when / then
    with pytest.raises(UsageError, match="never NULL"):
        compare(op, Sheet.count, None)


@pytest.mark.parametrize("op", ["eq", "ne"])
def test_non_null_column_compared_with_none_gives_no_null_test_advice(op):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, Sheet.count, None)
    assert "null()" not in f"{raised.value.args[0]} {raised.value.hint}"


@pytest.mark.parametrize(
    "column", [Sheet.maybe_count, Sheet.maybe_at], ids=["nullable", "nullable-datetime"]
)
@pytest.mark.parametrize("op", ORDERINGS)
def test_nullable_column_ordered_against_none_says_it_is_never_true_in_sql(op, column):
    # when / then
    with pytest.raises(UsageError, match="never true in SQL"):
        compare(op, column, None)


@pytest.mark.parametrize("op", ORDERINGS)
def test_non_null_column_ordered_against_none_says_it_is_never_null(op):
    # when / then
    with pytest.raises(UsageError, match="never NULL"):
        compare(op, Sheet.count, None)


@pytest.mark.parametrize("op", ORDERINGS)
def test_non_null_column_ordered_against_none_gives_no_null_test_advice(op):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, Sheet.count, None)
    assert "null()" not in f"{raised.value.args[0]} {raised.value.hint}"


@pytest.mark.parametrize(
    ("op", "advice"),
    [
        ("eq", "Sheet.switch.path(Switch.label).is_null()"),
        ("ne", "Sheet.switch.path(Switch.label).is_not_null()"),
    ],
    ids=["eq", "ne"],
)
def test_nullable_path_compared_with_none_hint_spells_the_path_access(op, advice):
    # given
    path = Sheet.switch.path(Switch.label)
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, path, None)
    assert advice in str(raised.value.hint)


@pytest.mark.parametrize(
    ("column", "name"),
    [(Sheet.count, "count"), (Sheet.maybe_count, "maybe_count"), (Sheet.maybe_at, "maybe_at")],
    ids=["non-null", "nullable", "nullable-datetime"],
)
@pytest.mark.parametrize("op", ORDERINGS)
def test_column_ordered_against_none_raises_usage_error_naming_the_field(op, column, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, column, None)
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


@pytest.mark.parametrize("op", OPS)
def test_column_compared_with_a_predicate_raises_usage_error_naming_the_field(op):
    # given
    predicate = Sheet.count == 1
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, Sheet.active, predicate)
    assert (raised.value.entity, raised.value.field) == (Sheet, "active")


@pytest.mark.parametrize("op", OPS)
def test_column_without_a_column_type_compared_with_a_predicate_reports_the_predicate_first(op):
    # given
    predicate = Sheet.count == 1
    # when / then
    with pytest.raises(UsageError, match="takes a value or a column") as raised:
        compare(op, Sheet.kind, predicate)
    assert (raised.value.entity, raised.value.field) == (Sheet, "kind")


def test_embedded_column_compared_with_none_reports_the_embedded_value_first():
    # when / then
    with pytest.raises(UsageError) as raised:
        compare("eq", Sheet.total, None)
    assert "path(" in str(raised.value.hint)


def test_field_of_a_value_compared_with_none_reports_not_an_entity_first():
    # when / then
    with pytest.raises(UsageError, match="not an entity"):
        compare("eq", Stamp.amount, None)


def test_enum_column_ordered_against_none_reports_the_enum_first():
    # when / then
    with pytest.raises(UsageError, match=r"(?i)enum"):
        compare("ge", Sheet.maybe_color, None)


def test_enum_column_ordered_against_a_wrong_value_reports_the_enum_first():
    # when / then
    with pytest.raises(UsageError, match=r"(?i)enum"):
        compare("ge", Sheet.color, 1)


def test_embedded_column_compared_with_a_predicate_reports_the_embedded_value_first():
    # given
    predicate = Sheet.count == 1
    # when / then
    with pytest.raises(UsageError) as raised:
        compare("eq", Sheet.total, predicate)
    assert "path(" in str(raised.value.hint)


def test_comparison_through_a_path_to_a_field_of_undefined_type_names_the_root_and_path():
    """The operator reads the value type at once; an undefined one is a ``UsageError`` there
    (design 8.2, "A check that needs the field's type")."""
    # given: Box.inner is Col[Later | None], and Later is never defined
    fresh = declare_holder_of_undefined_part()
    holder, box = fresh.get("Holder"), fresh.get("Box")
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = holder.box.path(box.inner) == 1
    assert (raised.value.entity, raised.value.field) == (holder, "box.inner")


@pytest.mark.parametrize(
    ("make", "fragment"),
    [
        (lambda: Stamp.amount == Decimal(1), "path(Stamp."),
        (lambda: Sheet.amount == Stamp.amount, "path(Stamp."),
    ],
    ids=["value-field-left", "value-field-right"],
)
def test_comparison_on_a_field_of_a_value_hint_names_the_path(make, fragment):
    # when / then
    with pytest.raises(UsageError) as raised:
        make()
    assert fragment in str(raised.value.hint)


@pytest.mark.parametrize(
    "make",
    [lambda: Stamped.amount == Decimal(1), lambda: Ledger.amount == Stamped.amount],
    ids=["event-field-left", "event-field-right"],
)
def test_comparison_on_a_field_of_an_event_hint_names_no_path(make):
    """An event's field is reached through no path: the hint only says to compare an entity's
    column (maintainer, 2026-12-01)."""
    # when / then
    with pytest.raises(UsageError) as raised:
        make()
    assert "path(" not in str(raised.value.hint)
    assert "an entity's column" in str(raised.value.hint)


@pytest.mark.parametrize(
    ("column", "name"),
    [
        (Sheet.maybe_level, "maybe_level"),
        (Sheet.maybe_hollow, "maybe_hollow"),
        (Sheet.maybe_anything, "maybe_anything"),
    ],
    ids=["int-enum", "enum-without-members", "object"],
)
@pytest.mark.parametrize("op", OPS)
def test_nullable_column_without_a_column_type_compared_with_none_says_no_column_type(
    op, column, name
):
    # when / then
    with pytest.raises(UsageError, match="Phase 1a has no column type") as raised:
        compare(op, column, None)
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


@pytest.mark.parametrize(
    ("column", "hint"),
    [
        (Sheet.maybe_level, NON_TEXT_ENUM_HINT),
        (Sheet.maybe_hollow, GENERIC_HINT),
        (Sheet.maybe_anything, GENERIC_HINT),
    ],
    ids=["int-enum", "enum-without-members", "object"],
)
@pytest.mark.parametrize("op", ["eq", "ne"])
def test_nullable_column_without_a_column_type_compared_with_none_gives_the_mappings_hint(
    op, column, hint
):
    # when / then
    with pytest.raises(UsageError) as raised:
        compare(op, column, None)
    assert raised.value.hint == hint


def test_comparing_with_server_now_raises_usage_error():
    # given: the database's clock is a server default, never an operand (#10)
    clock = server_now()
    # when / then
    with pytest.raises(UsageError, match="takes a value of type datetime, not ServerNow"):
        compare("ge", Order.created_at, clock)
