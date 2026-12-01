"""The wording that depends on a kind, one case per kind (``core/model/messages.py``).

Each message or hint that must differ by the kind of what it is about - a value field or an
event field, a field's or a relation's kind, the declaring class, nullability, a column or a
path column or a relation as a class access - is one table entry or function; a case here pins
each entry's text, so a kind that shares another's wording by mistake shows up as a failing row.
A declared type in a message is written by ``type_name``: a class by its qualified name, a
nullable one member by member (``Level | None``, no module prefix), like the non-null ``Level``.
"""

import pytest

from platina import UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.messages import (
    EVALUABLE,
    FIELD_KIND_NAMES,
    NULL_TESTS,
    RELATION_SHAPES,
    RELATION_SPECIFIER_ON_COL_HINTS,
    RELATION_SPECIFIERS,
    UNASSIGNABLE,
    Rejection,
    a,
    compared_record_hint,
    field_annotation_hint,
    in_none_hint,
    unannotated_hint,
    written_record_hint,
)
from tests.support.class_access import PATH_COLUMN, change_rejection, pickle_rejection
from tests.support.comparisons import Sheet, apply_operator
from tests.support.fields import Money
from tests.support.operations import untyped
from tests.support.relations import Order, Post

AMOUNT = ColumnRef(Money, "amount")


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (
            "value",
            "compare an entity's column; a part of an embedded value through its path "
            "(`Order.total.path(Money.<field>)`)",
        ),
        ("event", "compare an entity's column"),
    ],
)
def test_wording_compared_record_hint_by_record_kind(kind, expected):
    # when
    hint = compared_record_hint(kind, "Money")
    # then
    assert hint == expected


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (
            "value",
            "build a new Money with its constructor; to change an entity's embedded value, "
            "write the whole value (`Order.total.to(Money(...))`)",
        ),
        ("event", "build a new Money with its constructor"),
    ],
)
def test_wording_written_record_hint_by_record_kind(kind, expected):
    # when
    hint = written_record_hint(kind, "Money")
    # then
    assert hint == expected


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (
            "parent_fk",
            Rejection(
                "is the parent key of an owned child and never changes",
                "a child never moves to another parent: remove it and add a new one under the "
                "other parent",
            ),
        ),
        (
            "pk",
            Rejection(
                "is the primary key and never changes",
                "a row keeps its key; insert a new row for a new key",
            ),
        ),
        (
            "version",
            Rejection(
                "is the version column, which the engine sets",
                "the engine bumps version on every write; check it with expected_version",
            ),
        ),
    ],
)
def test_wording_unassignable_field_by_field_kind(kind, expected):
    # when
    rejection = UNASSIGNABLE[kind]
    # then
    assert rejection == expected


def test_wording_unassignable_fields_are_the_three_kinds():
    # when
    kinds = set(UNASSIGNABLE)
    # then
    assert kinds == {"parent_fk", "pk", "version"}


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("column", "a column"),
        ("pk", "the primary key"),
        ("fk", "a foreign key"),
        ("parent_fk", "the parent key of an owned child"),
        ("embedded", "a whole embedded value"),
        ("version", "the version column"),
    ],
)
def test_wording_field_kind_name_by_field_kind(kind, expected):
    # when
    name = FIELD_KIND_NAMES[kind]
    # then
    assert name == expected


@pytest.mark.parametrize(("negated", "expected"), [(False, "is_null()"), (True, "is_not_null()")])
def test_wording_null_test_by_negation(negated, expected):
    # when
    test = NULL_TESTS[negated]
    # then
    assert test == expected


@pytest.mark.parametrize(
    ("nullable", "expected"),
    [
        (True, "test for NULL with Money.amount.is_null() next to the in_()"),
        (False, "Money.amount is never NULL; remove the None"),
    ],
)
def test_wording_in_none_hint_by_nullability(nullable, expected):
    # when
    hint = in_none_hint(AMOUNT, nullable=nullable)
    # then
    assert hint == expected


@pytest.mark.parametrize(
    ("kind", "expected"), [("entity", "an entity"), ("value", "a value"), ("event", "an event")]
)
def test_wording_declaring_kind_with_its_article(kind, expected):
    # when
    named = a(kind)
    # then
    assert named == expected


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (
            "entity",
            "declare the field as `x: Col[...]`, or a relation as `Rel[...]` / `Owned[list[...]]`",
        ),
        ("value", "declare the field as `x: Col[...]`"),
        ("event", "declare the field as `x: Col[...]`"),
    ],
)
def test_wording_field_annotation_hint_by_declaring_kind(kind, expected):
    # when
    hint = field_annotation_hint(kind, "x")
    # then
    assert hint == expected


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (
            "entity",
            "annotate a relation `Rel[...]` (many_to_one, one_to_many) or `Owned[list[...]]` "
            "(owns_many)",
        ),
        ("value", "a value has no relations; declare them on an entity"),
        ("event", "an event has no relations; declare them on an entity"),
    ],
)
def test_wording_relation_specifier_on_col_hint_by_declaring_kind(kind, expected):
    # when
    hint = RELATION_SPECIFIER_ON_COL_HINTS[kind]
    # then
    assert hint == expected


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("relation", "annotate it: `x: Rel[...]` or `x: Owned[list[...]]` for a relation"),
        ("column", "annotate it: `x: Col[...] = column(...)`"),
    ],
)
def test_wording_unannotated_hint_by_descriptor_kind(kind, expected):
    # when
    hint = unannotated_hint(kind, "x")
    # then
    assert hint == expected


@pytest.mark.parametrize(
    ("owned", "expected"),
    [(True, "owns_many(...)"), (False, "many_to_one(via=...) or one_to_many(...)")],
)
def test_wording_relation_specifiers_by_ownership(owned, expected):
    # when
    specifiers = RELATION_SPECIFIERS[owned]
    # then
    assert specifiers == expected


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("many_to_one", "Rel[E] or Rel[E | None]"),
        ("one_to_many", "Rel[list[E]]"),
        ("owns_many", "Owned[list[E]]"),
    ],
)
def test_wording_relation_shape_by_relation_kind(kind, expected):
    # when
    shape = RELATION_SHAPES[kind]
    # then
    assert shape == expected


@pytest.mark.parametrize(
    ("wrapper", "expected"),
    [
        ("Col", "`Col[Annotated[Later | None, 7]]` rather than `Col[Annotated[Later, 7] | None]`"),
        ("Rel", "`Rel[Later]` or `Rel[Later | None]`: the target entity, named plainly"),
        ("Owned", "`Owned[list[Later]]`: the child entity, named plainly"),
    ],
)
def test_wording_evaluable_form_by_wrapper(wrapper, expected):
    # when
    form = EVALUABLE[wrapper]
    # then
    assert form == expected


@pytest.mark.parametrize(
    ("access", "message", "hint"),
    [
        (
            Order.number,
            "the column Order.number is a class access and is not pickled",
            "read it again from its class (`Order.number`); what is serialised is the "
            "operation it builds (`Op`)",
        ),
        (
            PATH_COLUMN,
            "the column Item.total.amount is a class access and is not pickled",
            "read it again from its class (`Item.total.path(Money.amount)`); what is "
            "serialised is the operation it builds (`Op`)",
        ),
        (
            Order.user,
            "the relation Order.user is a class access and is not pickled",
            "read it again from its class (`Order.user`)",
        ),
        (
            Post.comments,
            "the relation Post.comments is a class access and is not pickled",
            "read it again from its class (`Post.comments`)",
        ),
        (
            Order.items,
            "the relation Order.items is a class access and is not pickled",
            "read it again from its class (`Order.items`)",
        ),
    ],
    ids=["column", "path-column", "rel-column", "relation", "owned-relation"],
)
def test_wording_class_access_pickle_rejection_by_access_kind(access, message, hint):
    # when
    rejection = pickle_rejection(access)
    # then
    assert (rejection.args[0], rejection.hint) == (message, hint)


@pytest.mark.parametrize(
    ("access", "message", "hint"),
    [
        (
            Order.number,
            "the column Order.number cannot be changed",
            "a class access is read-only; declare fields in the class body",
        ),
        (
            PATH_COLUMN,
            "the column Item.total.amount cannot be changed",
            "a class access is read-only; declare fields in the class body",
        ),
        (
            Order.user,
            "the relation Order.user cannot be changed",
            "a class access is read-only; declare relations in the class body",
        ),
        (
            Post.comments,
            "the relation Post.comments cannot be changed",
            "a class access is read-only; declare relations in the class body",
        ),
        (
            Order.items,
            "the relation Order.items cannot be changed",
            "a class access is read-only; declare relations in the class body",
        ),
    ],
    ids=["column", "path-column", "rel-column", "relation", "owned-relation"],
)
def test_wording_class_access_change_rejection_by_access_kind(access, message, hint):
    # when
    rejection = change_rejection(access)
    # then
    assert (rejection.args[0], rejection.hint) == (message, hint)


@pytest.mark.parametrize(
    ("column", "message"),
    [
        (Sheet.level, "Sheet.level ==: Phase 1a has no column type for Level"),
        (Sheet.maybe_level, "Sheet.maybe_level ==: Phase 1a has no column type for Level | None"),
    ],
    ids=["non-null", "nullable"],
)
def test_wording_no_column_type_message_by_nullability(column, message):
    # when / then
    with pytest.raises(UsageError) as raised:
        apply_operator("eq", column, 1)
    assert raised.value.args[0] == message


@pytest.mark.parametrize(
    ("column", "message"),
    [
        (Sheet.name, "Sheet.name cannot be incremented: its type is str"),
        (Sheet.level, "Sheet.level cannot be incremented: its type is Level"),
        (Sheet.maybe_level, "Sheet.maybe_level cannot be incremented: its type is Level | None"),
    ],
    ids=["non-null-builtin", "non-null-class", "nullable-class"],
)
def test_wording_add_on_a_non_number_message_by_nullability(column, message):
    # when / then
    with pytest.raises(UsageError) as raised:
        untyped(column).add(1)
    assert raised.value.args[0] == message
