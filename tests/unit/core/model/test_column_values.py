"""The run-time value check behind comparisons, ``in_``, ``.to()`` and ``.add()`` (#9 part D).

One check, shared by the value forms of the six operators, every value of ``in_``, ``.to(value)``
and ``.add(delta)``. The declared type ``T`` is read as the checkers read it (``Annotated``
stripped, ``type`` aliases resolved, a ``NewType`` checked as its supertype) and decides which
run-time values are a ``T`` (design 8.2's table; one pair of tests per row, through ``==``): no
``bool`` for a number, no promotion but ``int`` for ``float``, exactly ``date`` for ``date``, a
member of the enum, a ``UUID`` for an ``Id``, ``isinstance`` for any other class. A type Phase 1a
has no column type for (``Literal``, a generic alias, ``object``, ``Any``, a union other than
``X | None``, a ``NewType`` over a union) rejects every value. A bare ``Id`` is checked as a
``UUID`` like ``Id[E]``. A ``type`` alias whose value names a type not defined yet is reported as
not defined yet, before any other rule. A node, an operation, a ``ColumnRef``, a relation class
access and an entity are not a ``T``. Each rejection is a ``UsageError`` naming the root owner
(``entity``) and the dotted field path (``field``); the hint of a wrong value says what to pass
(``pass a value of type int``).

``.to()`` and ``.add()`` apply the check after C1's own rejections (a key, ``version``, a parent
key, a path, a field of a value or an event, a nullable number), whose order stays; ``.to(None)``
is valid on a nullable column only.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from platina import UsageError
from platina.core.changes.types import build_op
from platina.core.expr.nodes import Compare, IsNull, Param
from platina.core.expr.pred import build_pred
from platina.core.expr.refs import ColumnRef
from platina.core.model.fields import column_ref
from tests.support.comparisons import (
    Color,
    Level,
    Shade,
    Sheet,
    Slot,
    SubSlot,
    Tone,
    declare_edge,
    ghost_box,
    ledger_key,
    new_ledger,
)
from tests.support.entities import Item, Order
from tests.support.fields import Money, Price, new_class
from tests.support.operations import untyped
from tests.support.relations import Order as RelationOrder

NAIVE = datetime(2026, 12, 1, 12, 0)
AWARE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
DAY = date(2026, 12, 1)
KEY = UUID("01890000-0000-7000-8000-0000000000d2")


# --------------------------------------------------------------------------- int


@pytest.mark.parametrize("value", [1, -5, Level.LOW], ids=["int", "negative", "int-enum-member"])
def test_value_check_on_an_int_column_accepts_ints_and_their_subclasses_but_bool(value):
    # when
    pred = Sheet.count == value
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(Sheet, "count"), Param(value)))


@pytest.mark.parametrize(
    "value", [True, 1.0, Decimal(1), "1"], ids=["bool", "float", "decimal", "str"]
)
def test_value_check_on_an_int_column_rejects_bool_float_decimal_and_str(value):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.count == value
    assert (raised.value.entity, raised.value.field) == (Sheet, "count")


# --------------------------------------------------------------------------- float


@pytest.mark.parametrize("value", [1.5, 1], ids=["float", "int"])
def test_value_check_on_a_float_column_accepts_floats_and_ints(value):
    # when
    pred = Sheet.ratio == value
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(Sheet, "ratio"), Param(value)))


@pytest.mark.parametrize("value", [True, Decimal(1), "1.5"], ids=["bool", "decimal", "str"])
def test_value_check_on_a_float_column_rejects_bool_decimal_and_str(value):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.ratio == value
    assert (raised.value.entity, raised.value.field) == (Sheet, "ratio")


# --------------------------------------------------------------------------- Decimal


def test_value_check_on_a_decimal_column_accepts_a_decimal():
    # when
    pred = Sheet.amount == Decimal("1.5")
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(Sheet, "amount"), Param(Decimal("1.5"))))


@pytest.mark.parametrize("value", [1, 1.0, True], ids=["int", "float", "bool"])
def test_value_check_on_a_decimal_column_rejects_int_float_and_bool(value):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.amount == value
    assert (raised.value.entity, raised.value.field) == (Sheet, "amount")


# --------------------------------------------------------------------------- bool


@pytest.mark.parametrize("value", [True, False])
def test_value_check_on_a_bool_column_accepts_a_bool(value):
    # when
    pred = Sheet.active == value
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(Sheet, "active"), Param(value)))


@pytest.mark.parametrize("value", [1, 0])
def test_value_check_on_a_bool_column_rejects_ints(value):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.active == value
    assert (raised.value.entity, raised.value.field) == (Sheet, "active")


# --------------------------------------------------------------------------- str


@pytest.mark.parametrize("value", ["x", "", Tone.SOFT], ids=["str", "empty", "str-enum-member"])
def test_value_check_on_a_str_column_accepts_strs_and_their_subclasses(value):
    # when
    pred = Sheet.name == value
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(Sheet, "name"), Param(value)))


@pytest.mark.parametrize("value", [1, b"x"], ids=["int", "bytes"])
def test_value_check_on_a_str_column_rejects_int_and_bytes(value):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.name == value
    assert (raised.value.entity, raised.value.field) == (Sheet, "name")


# --------------------------------------------------------------------------- date


def test_value_check_on_a_date_column_accepts_a_date():
    # when
    pred = Sheet.day == DAY
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(Sheet, "day"), Param(DAY)))


@pytest.mark.parametrize("value", [NAIVE, AWARE], ids=["naive-datetime", "aware-datetime"])
def test_value_check_on_a_date_column_rejects_a_datetime(value):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.day == value
    assert (raised.value.entity, raised.value.field) == (Sheet, "day")


# --------------------------------------------------------------------------- datetime


@pytest.mark.parametrize("value", [NAIVE, AWARE], ids=["naive", "aware"])
def test_value_check_on_a_datetime_column_accepts_a_datetime(value):
    # when
    pred = Sheet.at == value
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(Sheet, "at"), Param(value)))


def test_value_check_on_a_datetime_column_rejects_a_date():
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.at == DAY
    assert (raised.value.entity, raised.value.field) == (Sheet, "at")


# --------------------------------------------------------------------------- Enum


@pytest.mark.parametrize(
    ("column", "member"),
    [(Sheet.color, Color.BLUE), (Sheet.level, Level.HIGH), (Sheet.tone, Tone.LOUD)],
    ids=["enum", "int-enum", "str-enum"],
)
def test_value_check_on_an_enum_column_accepts_its_members(column, member):
    # when
    pred = column == member
    # then
    assert pred == build_pred(Compare("eq", column_ref(column), Param(member)))


@pytest.mark.parametrize(
    ("column", "value", "name"),
    [
        (Sheet.color, Shade.RED, "color"),
        (Sheet.color, "red", "color"),
        (Sheet.level, 1, "level"),
        (Sheet.tone, "soft", "tone"),
        (Sheet.level, Color.RED, "level"),
    ],
    ids=[
        "other-enum-member",
        "raw-value",
        "raw-int-on-int-enum",
        "raw-str-on-str-enum",
        "other-enum-on-int-enum",
    ],
)
def test_value_check_on_an_enum_column_rejects_other_members_and_raw_values(column, value, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = column == value
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


# --------------------------------------------------------------------------- Id[E]


def test_value_check_on_an_id_column_accepts_a_stored_key():
    # given: the key of a Ledger built under installed(...)
    key = ledger_key()
    # when
    pred = Sheet.ledger_id == key
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(Sheet, "ledger_id"), Param(key)))


def test_value_check_on_an_id_column_of_an_undefined_entity_accepts_a_uuid():
    # given: Box.inner is Col[Id[Ghost]], and Ghost is never defined
    box, inner = ghost_box()
    # when
    pred = inner == KEY
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(box, "inner"), Param(KEY)))


@pytest.mark.parametrize("value", [str(KEY), KEY.int], ids=["str", "int"])
def test_value_check_on_an_id_column_rejects_a_key_spelled_otherwise(value):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.ledger_id == value
    assert (raised.value.entity, raised.value.field) == (Sheet, "ledger_id")


def test_value_check_on_an_id_column_rejects_an_entity():
    # given
    ledger = new_ledger()
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.ledger_id == ledger
    assert (raised.value.entity, raised.value.field) == (Sheet, "ledger_id")


# --------------------------------------------------------------------------- @value


def test_value_check_on_an_embedded_value_accepts_its_value_class_in_to():
    # given
    money = Money(amount=Decimal(1))
    # when
    op = Sheet.total.to(money)
    # then
    assert op == build_op(ColumnRef(Sheet, "total"), "to", money)


def test_value_check_on_an_embedded_value_rejects_another_value_class_in_to():
    # given
    price = Price(amount=Decimal(1))
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Sheet.total).to(price)
    assert (raised.value.entity, raised.value.field) == (Sheet, "total")


# --------------------------------------------------------------------------- other classes


@pytest.mark.parametrize("make", [Slot, SubSlot], ids=["instance", "subclass-instance"])
def test_value_check_on_a_plain_class_column_accepts_its_instances(make):
    # given
    slot = make()
    # when
    pred = Sheet.slot == slot
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(Sheet, "slot"), Param(slot)))


def test_value_check_on_a_plain_class_column_rejects_what_is_not_an_instance():
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.slot == 1
    assert (raised.value.entity, raised.value.field) == (Sheet, "slot")


# --------------------------------------------------------------------------- spellings of T


@pytest.mark.parametrize(
    ("column", "value"),
    [
        (Sheet.score, 1),
        (Sheet.tagged, 1),
        (Sheet.aliased, Decimal(1)),
        (Sheet.maybe_aliased, 1),
        (Sheet.maybe_count, 1),
    ],
    ids=["new-type-of-int", "annotated-int", "decimal-alias", "nullable-int-alias", "nullable"],
)
def test_value_check_reads_the_type_through_new_type_annotated_and_aliases(column, value):
    # when
    pred = column == value
    # then
    assert pred == build_pred(Compare("eq", column_ref(column), Param(value)))


@pytest.mark.parametrize(
    ("column", "value", "name"),
    [
        (Sheet.score, True, "score"),
        (Sheet.tagged, True, "tagged"),
        (Sheet.aliased, 1, "aliased"),
        (Sheet.maybe_aliased, "1", "maybe_aliased"),
        (Sheet.maybe_count, "1", "maybe_count"),
    ],
    ids=["new-type-of-int", "annotated-int", "decimal-alias", "nullable-int-alias", "nullable"],
)
def test_value_check_rejects_through_new_type_annotated_and_aliases(column, value, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = column == value
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


# --------------------------------------------------------------------------- no column type


@pytest.mark.parametrize(
    ("column", "value", "name"),
    [
        (Sheet.kind, "a", "kind"),
        (Sheet.tags, ["a"], "tags"),
        (Sheet.anything, 1, "anything"),
        (Sheet.loose, 1, "loose"),
        (Sheet.either, 1, "either"),
    ],
    ids=["literal", "generic-alias", "object", "any", "union"],
)
def test_value_check_on_a_type_without_a_column_type_raises_usage_error(column, value, name):
    # when / then
    with pytest.raises(UsageError, match="Phase 1a has no column type for") as raised:
        _ = column == value
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


def test_value_check_on_a_new_type_over_a_union_raises_usage_error_for_no_column_type():
    # given: Edge.maybe_int is Col[MaybeInt], MaybeInt = NewType("MaybeInt", int | None)
    edge = declare_edge().get("Edge")
    # when / then
    with pytest.raises(UsageError, match="Phase 1a has no column type for") as raised:
        _ = edge.maybe_int == 1
    assert (raised.value.entity, raised.value.field) == (edge, "maybe_int")


# --------------------------------------------------------------------------- edges of T


def test_value_check_on_a_bare_id_column_accepts_a_uuid():
    # given: Edge.bare_id is Col[Id]
    edge = declare_edge().get("Edge")
    # when
    pred = edge.bare_id == KEY
    # then
    assert pred == build_pred(Compare("eq", ColumnRef(edge, "bare_id"), Param(KEY)))


@pytest.mark.parametrize(
    "use",
    [
        lambda column: column == 1,
        lambda column: column == None,  # noqa: E711
        lambda column: column < 1,
        lambda column: column.in_(1),
        lambda column: column.is_null(),
    ],
    ids=["eq-value", "eq-none", "ordering", "in", "is-null"],
)
def test_operator_on_an_alias_to_a_name_defined_later_says_it_is_not_defined_yet(use):
    # given: Edge.maybe_later is Col[MaybeLater], type MaybeLater = Later | None, no Later yet
    edge = declare_edge().get("Edge")
    # when / then
    with pytest.raises(UsageError, match="not defined yet") as raised:
        use(edge.maybe_later)
    assert (raised.value.entity, raised.value.field) == (edge, "maybe_later")


def test_operator_on_an_alias_resolves_once_the_later_name_is_defined():
    # given
    fresh = declare_edge()
    fresh.define("Later", new_class("Later"))
    edge = fresh.get("Edge")
    # when
    pred = edge.maybe_later.is_null()
    # then
    assert pred == build_pred(IsNull(ColumnRef(edge, "maybe_later"), False))


# --------------------------------------------------------------------------- the hint


def test_value_check_mismatch_hint_names_the_type_to_pass():
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.count == "1"
    assert "pass a value of type int" in str(raised.value.hint)


# --------------------------------------------------------------------------- not a value


@pytest.mark.parametrize(
    "candidate",
    [
        Param(1),
        build_op(ColumnRef(Sheet, "count"), "to", 1),
        ColumnRef(Sheet, "count"),
        RelationOrder.items,
    ],
    ids=["node", "op", "column-ref", "relation-access"],
)
def test_value_check_rejects_nodes_operations_refs_and_relation_accesses(candidate):
    # when / then
    with pytest.raises(UsageError) as raised:
        _ = Sheet.count == candidate
    assert (raised.value.entity, raised.value.field) == (Sheet, "count")


# --------------------------------------------------------------------------- .to() and .add()


def test_column_to_none_on_a_nullable_column_returns_a_to_op():
    # when
    op = Sheet.maybe_count.to(None)
    # then
    assert op == build_op(ColumnRef(Sheet, "maybe_count"), "to", None)


def test_column_to_none_on_a_non_null_column_raises_usage_error_naming_the_field():
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Sheet.count).to(None)
    assert (raised.value.entity, raised.value.field) == (Sheet, "count")


@pytest.mark.parametrize(
    ("column", "value", "name"),
    [
        (Sheet.count, "x", "count"),
        (Sheet.day, NAIVE, "day"),
        (Sheet.count, True, "count"),
        (Sheet.color, "red", "color"),
    ],
    ids=["str-on-int", "datetime-on-date", "bool-on-int", "raw-enum-value"],
)
def test_column_to_with_a_value_that_is_not_a_t_raises_usage_error_naming_the_field(
    column, value, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(column).to(value)
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


def test_column_to_with_an_int_enum_member_on_an_int_column_returns_a_to_op():
    # when
    op = Sheet.count.to(Level.LOW)
    # then
    assert op == build_op(ColumnRef(Sheet, "count"), "to", Level.LOW)


@pytest.mark.parametrize(
    ("column", "delta", "name"),
    [(Sheet.count, True, "count"), (Sheet.count, 1.5, "count"), (Sheet.amount, 1, "amount")],
    ids=["bool-on-int", "float-on-int", "int-on-decimal"],
)
def test_column_add_with_a_delta_that_is_not_a_t_raises_usage_error_naming_the_field(
    column, delta, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(column).add(delta)
    assert (raised.value.entity, raised.value.field) == (Sheet, name)


def test_column_add_of_an_int_on_a_float_column_returns_an_add_op():
    # when
    op = Sheet.ratio.add(1)
    # then
    assert op == build_op(ColumnRef(Sheet, "ratio"), "add", 1)


@pytest.mark.parametrize(
    ("call", "fragment"),
    [
        (lambda: untyped(Order.id).to("x"), "primary key"),
        (lambda: untyped(Order.version).to("x"), "version column"),
        (lambda: untyped(Item.order_id).to("x"), "parent key"),
        (lambda: untyped(Order.total.path(Money.amount)).to("x"), "through a path"),
        (lambda: untyped(Money.amount).to("x"), "not an entity"),
        (lambda: untyped(Order.version).add(True), "version column"),
        (lambda: untyped(Sheet.maybe_count).add("x"), "NULL"),
        (lambda: untyped(Sheet.name).add("x"), "cannot be incremented"),
    ],
    ids=[
        "to-key",
        "to-version",
        "to-parent-key",
        "to-path",
        "to-value-field",
        "add-version",
        "add-nullable",
        "add-non-number",
    ],
)
def test_column_to_and_add_report_c1_rejections_before_the_value_check(call, fragment):
    # when / then
    with pytest.raises(UsageError) as raised:
        call()
    assert fragment in str(raised.value.args[0])
