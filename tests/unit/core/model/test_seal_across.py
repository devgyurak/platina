"""Seal's checks across classes (#9 part E2: F8 names, O1-O8 ownership; ADR-0010 proposals 2
and 5).

F8: two entities with one table; two columns of one entity with one SQL name, after an embedded
field's prefix expansion; a table or column name over 63 bytes in UTF-8 (PostgreSQL's
identifier limit); a column named like a PostgreSQL system column (``tableoid``, ``xmin``,
``cmin``, ``xmax``, ``cmax``, ``ctid``); a table name, or a column name after an embedded field's
prefix, holding a NUL (U+0000) - "holds a NUL character" (``field`` ``None`` for the table, the
embedded field for a column, whose name the message shows).

O1-O8, each a ``SealError`` naming both declarations: an ``owns_many`` over a plain ``fk``; a
``parent_fk`` that no ``owns_many`` names, or that two name, or whose target is not the class
whose ``owns_many`` names it; ``owns_many`` on a class without ``aggregate_root=True``; a class
with a ``parent_fk`` that is an aggregate root, declares ``owns_many`` or has a second
``parent_fk``; an identity-keyed class that declares ``owns_many``. ``many_to_one(via=...)``
over a ``parent_fk`` is allowed.

Order: per entity, its table name's length, then each column's name; then the tables across
entities; then ownership. A 63-byte name (ASCII or UTF-8) is within the limit.
"""

import pytest

from platina import SealError
from tests.support.seal import SPAN, ownership_module, seal_modules, thing_module

# --------------------------------------------------------------------------- F8: names


def test_seal_two_entities_with_one_table_raises_seal_error_naming_it():
    # given: User's table is "users"
    module = thing_module(table="users")
    # when / then
    with pytest.raises(SealError, match="users"):
        seal_modules(module)


def test_seal_two_entities_with_one_table_names_both_classes_on_the_later_one():
    # given
    module = thing_module(table="users")
    # when / then
    with pytest.raises(SealError, match="Thing and User both declare the table 'users'") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, None)


@pytest.mark.parametrize(
    ("lines", "name"),
    [
        (
            ("total_amount: Col[Decimal]", 'total: Col[Money] = embedded(prefix="total_")'),
            "total_amount",
        ),
        (
            ('total: Col[Money] = embedded(prefix="total_")', "total_currency: Col[str]"),
            "total_currency",
        ),
        (
            ('a: Col[Money] = embedded(prefix="x_")', 'b: Col[Money] = embedded(prefix="x_")'),
            "x_amount",
        ),
        (('a: Col[Money] = embedded(prefix="")', "amount: Col[Decimal]"), "amount"),
    ],
    ids=["column-then-embedded", "embedded-then-column", "two-embedded", "empty-prefix"],
)
def test_seal_two_columns_with_one_sql_name_raise_seal_error_naming_it(lines, name):
    # given
    module = thing_module(*lines)
    # when / then
    with pytest.raises(SealError, match=name) as raised:
        seal_modules(module)
    assert raised.value.entity is module.Thing


@pytest.mark.parametrize(
    ("lines", "field", "labels"),
    [
        (
            ("total_amount: Col[Decimal]", 'total: Col[Money] = embedded(prefix="total_")'),
            "total",
            "total.amount and total_amount",
        ),
        (
            ('total: Col[Money] = embedded(prefix="total_")', "total_currency: Col[str]"),
            "total_currency",
            "total_currency and total.currency",
        ),
        (
            ('a: Col[Money] = embedded(prefix="x_")', 'b: Col[Money] = embedded(prefix="x_")'),
            "b",
            "b.amount and a.amount",
        ),
    ],
    ids=["column-then-embedded", "embedded-then-column", "two-embedded"],
)
def test_seal_two_columns_with_one_sql_name_name_both_paths_on_the_later_field(
    lines, field, labels
):
    # given
    module = thing_module(*lines)
    # when / then
    with pytest.raises(SealError, match=labels) as raised:
        seal_modules(module)
    assert raised.value.field == field


@pytest.mark.parametrize(
    "table",
    ["t" * 64, "é" * 32],
    ids=["64-ascii-bytes", "32-two-byte-characters"],
)
def test_seal_table_name_over_63_bytes_raises_seal_error(table):
    # given
    module = thing_module(table=table)
    # when / then
    with pytest.raises(SealError, match=table) as raised:
        seal_modules(module)
    assert raised.value.entity is module.Thing


@pytest.mark.parametrize(
    "table",
    ["t" * 63, "é" * 31 + "t"],
    ids=["63-ascii-bytes", "63-utf8-bytes"],
)
def test_seal_table_name_of_63_bytes_seals(table):
    # given
    module = thing_module(table=table)
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.entity(module.Thing).table == table


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("a" * 64 + ": Col[int]", "a" * 64),
        ("é" * 32 + ": Col[int]", "é" * 32),
        ('m: Col[Money] = embedded(prefix="' + "p" * 58 + '")', "p" * 58 + "amount"),
    ],
    ids=["64-ascii-bytes", "32-two-byte-characters", "prefix-expansion"],
)
def test_seal_column_name_over_63_bytes_raises_seal_error(line, name):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError, match=name) as raised:
        seal_modules(module)
    assert raised.value.entity is module.Thing


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ("a" * 64 + ": Col[int]", "a" * 64),
        ('m: Col[Money] = embedded(prefix="' + "p" * 58 + '")', "m"),
    ],
    ids=["column", "prefix-expansion"],
)
def test_seal_column_name_over_63_bytes_names_the_field(line, field):
    # given
    module = thing_module(line)
    # when / then
    with pytest.raises(SealError, match="longer than 63 bytes") as raised:
        seal_modules(module)
    assert raised.value.field == field


@pytest.mark.parametrize(
    "name",
    ["a" * 63, "é" * 31 + "b"],
    ids=["63-ascii-bytes", "63-utf8-bytes"],
)
def test_seal_column_name_of_63_bytes_seals(name):
    # given
    module = thing_module(f"{name}: Col[int]")
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.entity(module.Thing).column(name).name == name


def test_seal_table_name_holding_a_nul_raises_seal_error():
    # given: the source text spells the NUL as an escape
    module = thing_module(table="ord\\x00ers")
    # when / then
    with pytest.raises(SealError, match="holds a NUL character") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, None)


def test_seal_embedded_prefix_holding_a_nul_raises_seal_error_naming_the_column():
    # given: the source text spells the NUL as an escape
    module = thing_module('total: Col[Money] = embedded(prefix="to\\x00tal_")')
    # when / then
    with pytest.raises(SealError, match="holds a NUL character") as raised:
        seal_modules(module)
    assert ("'to\\x00tal_amount'" in str(raised.value.args[0]), raised.value.field) == (
        True,
        "total",
    )


def test_seal_checks_the_table_name_before_column_names():
    # given
    module = thing_module("a" * 64 + ": Col[int]", table="t" * 64)
    # when / then
    with pytest.raises(SealError, match="table name") as raised:
        seal_modules(module)
    assert raised.value.field is None


def test_seal_checks_column_names_before_tables_across_entities():
    # given: Thing reuses User's table and has a 64-byte column name
    module = thing_module("a" * 64 + ": Col[int]", table="users")
    # when / then
    with pytest.raises(SealError, match="longer than 63 bytes") as raised:
        seal_modules(module)
    assert raised.value.field == "a" * 64


def test_seal_checks_names_before_ownership():
    # given: a 64-byte column name, and a parent_fk that no owns_many names
    module = thing_module(
        "a" * 64 + ": Col[int]", "root_id: Col[Id[Root]] = parent_fk(lambda: Root)"
    )
    # when / then
    with pytest.raises(SealError, match="longer than 63 bytes") as raised:
        seal_modules(module)
    assert raised.value.field == "a" * 64


@pytest.mark.parametrize("name", ["tableoid", "xmin", "cmin", "xmax", "cmax", "ctid"])
def test_seal_column_named_like_a_system_column_raises_seal_error(name):
    # given
    module = thing_module(f"{name}: Col[int]")
    # when / then
    with pytest.raises(SealError, match=f"'{name}' is a PostgreSQL system column") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, name)


def test_seal_embedded_part_named_like_a_system_column_raises_seal_error():
    # given: Span's field "min" under the prefix "x" is the column "xmin"
    module = thing_module('span: Col[Span] = embedded(prefix="x")', after=SPAN)
    # when / then
    with pytest.raises(SealError, match="xmin") as raised:
        seal_modules(module)
    assert raised.value.entity is module.Thing


def test_seal_column_name_containing_a_system_column_name_seals():
    # given
    module = thing_module("xmin_at: Col[int]", 'c: Col[Money] = embedded(prefix="c")')
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.entity(module.Thing).columns[1].name == "xmin_at"


# --------------------------------------------------------------------------- O1-O8: ownership


@pytest.mark.parametrize(
    ("case", "first", "second"),
    [
        ("owns-many-over-a-plain-fk", "Order.payments", "Payment.order_id"),
        ("parent-fk-no-owns-many-names", "Item.order_id", "Order"),
        ("parent-fk-two-owns-many-name", "Order.items", "Order.more_items"),
        ("parent-fk-of-another-class", "Cart.items", "Item.order_id"),
        ("owns-many-on-a-class-that-is-not-a-root", "Order.items", "Order"),
        ("child-is-an-aggregate-root", "order_id", "aggregate_root"),
        ("child-declares-owns-many", "Item.parts", "Item"),
        ("child-has-a-second-parent-fk", "order_id", "cart_id"),
        ("identity-key-root-owns-many", "Tally.ticks", "identity"),
    ],
    ids=["O1", "O2", "O3", "O4", "O5", "O6-root", "O7-owns-many", "O7-second-parent-fk", "O8"],
)
def test_seal_ownership_rule_raises_seal_error_naming_both_declarations(case, first, second):
    # given
    module = ownership_module(case)
    # when / then
    with pytest.raises(SealError, match=first) as raised:
        seal_modules(module)
    assert second in str(raised.value)


@pytest.mark.parametrize(
    ("case", "fragment", "entity", "field"),
    [
        ("owns-many-over-a-plain-fk", "a foreign key, not a parent_fk", "Order", "payments"),
        (
            "parent-fk-no-owns-many-names",
            "is a parent_fk that no owns_many names",
            "Item",
            "order_id",
        ),
        ("parent-fk-two-owns-many-name", "both own Item through order_id", "Order", "more_items"),
        ("parent-fk-of-another-class", "which points to Order, not Cart", "Cart", "items"),
        (
            "owns-many-on-a-class-that-is-not-a-root",
            "Order is not declared aggregate_root=True",
            "Order",
            "items",
        ),
        ("child-is-an-aggregate-root", "an owned child is not a root", "Item", "order_id"),
        ("child-declares-owns-many", "ownership is one level deep", "Item", "parts"),
        ("child-has-a-second-parent-fk", "an owned child has one root", "Item", "cart_id"),
        ("identity-key-root-owns-many", "on an identity-key root", "Tally", "ticks"),
    ],
    ids=["O1", "O2", "O3", "O4", "O5", "O6-root", "O7-owns-many", "O7-second-parent-fk", "O8"],
)
def test_seal_ownership_rule_is_reported_by_its_own_rule_on_its_field(
    case, fragment, entity, field
):
    # given
    module = ownership_module(case)
    # when / then
    with pytest.raises(SealError, match=fragment) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.__dict__[entity], field)


def test_seal_many_to_one_over_a_parent_fk_satisfies_the_ownership_rules():
    # given
    module = ownership_module("many-to-one-over-a-parent-fk")
    # when
    sealed = seal_modules(module)
    # then
    assert sealed.entity(module.Item).root is module.Order
