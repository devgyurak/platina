"""``Column.add(delta)``: an increment as an ``Op`` (#9 part C1, decisions 4f and 4g).

Allowed on columns whose value type is exactly ``int``, ``float`` or ``Decimal``, also through a
path into an embedded value; the value type is read as the checkers read it (``Annotated``
stripped, ``type`` aliases resolved, unions flattened). Rejected at the call with a ``UsageError`` naming the root owner
(``entity``) and the dotted field path (``field``): an ``Expr`` delta; a field of a ``@value`` or
an ``@event`` (only an entity's row is written); a key, an ``fk``, a parent
key, ``version_column()`` or a whole embedded value (the types accept the ``Col[int]`` ones, the
run-time rule stays); a nullable number (NULL + n is NULL); any other value type (a ``NewType``
of ``int`` included: the value type is exactly a number or not; the message names a ``NewType``
by its name, not its module), checked
before nullability so ``Col[str | None]`` reports the non-numeric error; a path whose field type
is not defined yet (the ``declared_type`` error, naming the root owner and the dotted path).
"""

from decimal import Decimal

import pytest

from platina import UsageError
from platina.core.changes.types import build_op
from platina.core.expr.refs import ColumnRef
from tests.support.entities import Counter, Item, Order
from tests.support.fields import Money
from tests.support.operations import (
    Counted,
    Fee,
    Ledger,
    Meter,
    Tally,
    Wallet,
    declare_holder_of_undefined_part,
    expr_operand,
    untyped,
)


@pytest.mark.parametrize(
    ("column", "delta", "name"),
    [
        (Ledger.quantity, 1, "quantity"),
        (Ledger.ratio, 1.5, "ratio"),
        (Ledger.ratio, 1, "ratio"),
        (Ledger.price, Decimal(1), "price"),
    ],
    ids=["int", "float", "int-delta-on-float", "decimal"],
)
def test_column_add_returns_an_add_op_on_the_column_ref(column, delta, name):
    # when
    op = column.add(delta)
    # then
    assert op == build_op(ColumnRef(Ledger, name), "add", delta)


@pytest.mark.parametrize(
    ("column", "delta", "name"),
    [(Meter.tagged, 1, "tagged"), (Meter.amount, Decimal(1), "amount")],
    ids=["annotated-int", "decimal-alias"],
)
def test_column_add_looks_through_annotated_and_type_aliases(column, delta, name):
    # when
    op = column.add(delta)
    # then
    assert op == build_op(ColumnRef(Meter, name), "add", delta)


def test_column_add_through_a_path_returns_an_add_op_on_the_nested_ref():
    # given
    path = Wallet.balance.path(Money.amount)
    # when
    op = path.add(Decimal(1))
    # then
    assert op == build_op(
        ColumnRef(Wallet, "balance", ColumnRef(Money, "amount")), "add", Decimal(1)
    )


@pytest.mark.parametrize("kind", ["column", "path", "pred"])
def test_column_add_with_an_expr_delta_raises_usage_error_naming_the_field(kind):
    # given
    operand = expr_operand(kind)
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Ledger.quantity).add(operand)
    assert (raised.value.entity, raised.value.field) == (Ledger, "quantity")


@pytest.mark.parametrize(
    ("column", "entity", "name"),
    [
        (Order.id, Order, "id"),
        (Counter.id, Counter, "id"),
        (Order.user_id, Order, "user_id"),
        (Ledger.counter_id, Ledger, "counter_id"),
        (Item.order_id, Item, "order_id"),
        (Tally.counter_id, Tally, "counter_id"),
        (Order.version, Order, "version"),
        (Order.total, Order, "total"),
    ],
    ids=[
        "uuid7-key",
        "identity-key",
        "id-fk",
        "int-fk",
        "parent-key",
        "int-parent-key",
        "version",
        "embedded",
    ],
)
def test_column_add_on_a_key_version_or_embedded_value_raises_usage_error(column, entity, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        column.add(1)
    assert (raised.value.entity, raised.value.field) == (entity, name)


@pytest.mark.parametrize(
    ("column", "fragment"),
    [
        (Counter.id, "primary key"),
        (Ledger.counter_id, "foreign key"),
        (Item.order_id, "parent key"),
        (Tally.counter_id, "parent key"),
        (Order.version, "version column"),
        (Order.total, "embedded value"),
    ],
    ids=["identity-key", "int-fk", "parent-key", "int-parent-key", "version", "embedded"],
)
def test_column_add_on_a_key_version_or_embedded_value_message_names_its_kind(column, fragment):
    # when / then
    with pytest.raises(UsageError) as raised:
        column.add(1)
    assert fragment in str(raised.value.args[0])


@pytest.mark.parametrize(
    ("column", "entity", "name"),
    [
        (Ledger.discount, Ledger, "discount"),
        (Meter.maybe_decimal, Meter, "maybe_decimal"),
        (Meter.maybe_float, Meter, "maybe_float"),
        (Meter.maybe_int, Meter, "maybe_int"),
        (Meter.tagged_maybe, Meter, "tagged_maybe"),
        (Meter.fee.path(Fee.amount), Meter, "fee.amount"),
    ],
    ids=["int", "decimal", "float", "alias", "annotated", "path"],
)
def test_column_add_on_a_nullable_number_raises_usage_error_naming_the_field(column, entity, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(column).add(1)
    assert (raised.value.entity, raised.value.field) == (entity, name)


@pytest.mark.parametrize(
    "column",
    [
        Ledger.discount,
        Meter.maybe_decimal,
        Meter.maybe_float,
        Meter.maybe_int,
        Meter.tagged_maybe,
        Meter.fee.path(Fee.amount),
    ],
    ids=["int", "decimal", "float", "alias", "annotated", "path"],
)
def test_column_add_on_a_nullable_number_message_names_null(column):
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(column).add(1)
    assert "NULL" in str(raised.value.args[0])


def test_column_add_on_a_nullable_non_number_reports_the_type_not_null():
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Order.note).add(1)
    assert "NULL" not in str(raised.value.args[0])


@pytest.mark.parametrize(
    ("column", "name"),
    [
        (Ledger.label, "label"),
        (Ledger.paid, "paid"),
        (Ledger.status, "status"),
        (Ledger.rank, "rank"),
        (Ledger.code, "code"),
        (Ledger.user_ref, "user_ref"),
        (Ledger.user_no, "user_no"),
    ],
    ids=["str", "bool", "enum", "int-enum", "str-enum", "id-column", "new-type-of-int"],
)
def test_column_add_on_a_non_numeric_value_type_raises_usage_error(column, name):
    # when / then
    with pytest.raises(UsageError) as raised:
        column.add(1)
    assert (raised.value.entity, raised.value.field) == (Ledger, name)


@pytest.mark.parametrize(
    ("column", "delta", "owner", "name"),
    [
        (Money.amount, Decimal(1), Money, "amount"),
        (Counted.amount, 1, Counted, "amount"),
    ],
    ids=["value-field", "event-field"],
)
def test_column_add_on_a_field_of_a_value_or_event_raises_usage_error_naming_the_field(
    column, delta, owner, name
):
    # when / then
    with pytest.raises(UsageError) as raised:
        column.add(delta)
    assert (raised.value.entity, raised.value.field) == (owner, name)


def test_column_add_on_a_field_of_a_value_message_says_it_is_not_an_entity():
    # when / then
    with pytest.raises(UsageError, match="not an entity"):
        Money.amount.add(Decimal(1))


def test_column_add_on_a_field_of_an_event_hint_says_nothing_of_embedded_values():
    """An event is never embedded: the hint does not tell how to write an embedded value."""
    # when / then
    with pytest.raises(UsageError) as raised:
        Counted.amount.add(1)
    assert raised.value.hint == "build a new Counted with its constructor"


@pytest.mark.parametrize(
    ("column", "delta"),
    [(Money.currency, 1), (Fee.amount, Decimal(1)), (Money.amount, Order.number)],
    ids=["non-numeric", "nullable", "operand-delta"],
)
def test_column_add_on_a_field_of_a_value_reports_not_an_entity_before_other_checks(column, delta):
    # when / then
    with pytest.raises(UsageError, match="not an entity"):
        untyped(column).add(delta)


def test_column_add_on_a_new_type_of_int_message_names_the_new_type():
    # when / then
    with pytest.raises(UsageError, match=r"cannot be incremented: its type is .*UserNo"):
        untyped(Ledger.user_no).add(1)


def test_column_add_through_a_path_to_a_non_numeric_field_raises_usage_error():
    # given
    path = Wallet.balance.path(Money.currency)
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(path).add(1)
    assert (raised.value.entity, raised.value.field) == (Wallet, "balance.currency")


def test_column_add_through_a_path_to_a_field_of_undefined_type_names_the_root_and_path():
    # given: Box.inner is Col[Later | None], and Later is never defined
    fresh = declare_holder_of_undefined_part()
    holder, box = fresh.get("Holder"), fresh.get("Box")
    # when / then
    with pytest.raises(UsageError) as raised:
        holder.box.path(box.inner).add(1)
    assert (raised.value.entity, raised.value.field) == (holder, "box.inner")


def test_column_add_on_a_new_type_message_names_the_new_type_without_its_module():
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(Ledger.user_no).add(1)
    assert raised.value.args[0] == "Ledger.user_no cannot be incremented: its type is UserNo"
