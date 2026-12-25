"""``@value``: a keyword-only, frozen, ordered value class over ``Col`` fields (#9 part B1).

The constructor is keyword-only (maintainer, 2026-11-30). Only ``column`` declares a value's
field; every other misuse is a ``UsageError`` when the class is decorated or created.
"""

import inspect
import operator
from decimal import Decimal

import pytest

from platina import UsageError, embedded, fk, parent_fk, pk, version_column
from tests.support.fields import (
    Money,
    Note,
    Order,
    Price,
    Version,
    declare_box,
    declare_in_fresh_module,
    declare_plain_subclass_of_value,
    declare_value_decorated_twice,
    declare_value_defining,
    declare_value_inheriting_fields,
    declare_value_inheriting_post_init,
    declare_value_subclass,
    declare_value_with_a_unique_field,
    declare_value_with_annotation_not_col,
    declare_value_with_default,
    declare_value_with_own_repr,
    declare_value_with_plain_default,
    declare_value_with_post_init,
    declare_value_with_quoted_annotation,
    declare_value_with_server_default,
    declare_value_with_specifier,
    declare_value_with_unannotated_col,
    parameter_shapes,
)
from tests.support.string_annotations import declare_value_with_string_annotations

# --------------------------------------------------------------------------- constructor


def test_value_constructor_with_positional_argument_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        Money(Decimal(1))  # type: ignore[misc]


def test_value_constructor_without_required_argument_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        Money()  # type: ignore[call-arg]


def test_value_constructor_with_unknown_keyword_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        Money(amount=Decimal(1), rate=Decimal(2))  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "build",
    [lambda: Money(Decimal(1)), lambda: Money()],  # type: ignore[misc, call-arg]
    ids=["positional", "missing"],
)
def test_value_constructor_type_error_names_the_class(build):
    # when / then
    with pytest.raises(TypeError, match=r"^Money\("):
        build()


def test_value_init_called_again_raises_usage_error():
    # given
    money = Money(amount=Decimal(1))
    # when / then
    with pytest.raises(UsageError):
        money.__init__(amount=Decimal(9))


def test_value_init_called_again_message_says_a_value():
    # given
    money = Money(amount=Decimal(1))
    # when / then
    with pytest.raises(UsageError) as raised:
        money.__init__(amount=Decimal(9))
    assert raised.value.args[0] == "Money.__init__ was called on a value that is already built"


def test_value_init_called_again_leaves_the_value_unchanged():
    # given
    money = Money(amount=Decimal(1))
    # when
    with pytest.raises(UsageError):
        money.__init__(amount=Decimal(9))
    # then
    assert money.amount == Decimal(1)


def test_value_signature_follows_declaration_order_with_required_after_defaulted():
    # when
    shapes = parameter_shapes(Version)
    # then
    assert shapes == [
        ("patch", inspect.Parameter.KEYWORD_ONLY, 0),
        ("major", inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.empty),
    ]


def test_value_none_default_fills_the_omitted_field():
    # when
    note = Note()
    # then
    assert note.text is None


def test_value_none_default_is_the_signature_default():
    # when
    shapes = parameter_shapes(Note)
    # then
    assert shapes == [("text", inspect.Parameter.KEYWORD_ONLY, None)]


@pytest.mark.parametrize(
    ("method", "qualname"),
    [
        ("__init__", "Money.__init__"),
        ("__eq__", "Money.__eq__"),
        ("__hash__", "Money.__hash__"),
        ("__lt__", "Money.__lt__"),
        ("__ge__", "Money.__ge__"),
        ("__repr__", "Money.__repr__"),
        ("__setattr__", "Money.__setattr__"),
    ],
)
def test_value_generated_method_qualname_names_the_class(method, qualname):
    # when
    generated = getattr(Money, method)
    # then
    assert generated.__qualname__ == qualname


@pytest.mark.parametrize("method", ["__init__", "__eq__", "__lt__", "__repr__", "__setattr__"])
def test_value_generated_method_module_is_the_class_module(method):
    # when
    generated = getattr(Money, method)
    # then
    assert generated.__module__ == Money.__module__


def test_value_signature_is_keyword_only_with_the_column_default():
    # when
    shapes = parameter_shapes(Money)
    # then
    assert shapes == [
        ("amount", inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.empty),
        ("currency", inspect.Parameter.KEYWORD_ONLY, "KRW"),
    ]


# --------------------------------------------------------------------------- value semantics


def test_value_with_equal_fields_is_equal():
    # when
    left, right = Money(amount=Decimal(1)), Money(amount=Decimal(1), currency="KRW")
    # then
    assert left == right


def test_value_with_equal_fields_has_equal_hash():
    # when
    left, right = Money(amount=Decimal(1)), Money(amount=Decimal(1), currency="KRW")
    # then
    assert hash(left) == hash(right)


@pytest.mark.parametrize(
    "other",
    [Money(amount=Decimal(2)), Money(amount=Decimal(1), currency="USD")],
    ids=["other-amount", "other-currency"],
)
def test_value_with_another_field_value_is_not_equal(other):
    # when
    money = Money(amount=Decimal(1))
    # then
    assert money != other


def test_value_is_not_equal_to_another_class_with_the_same_fields():
    # when
    equal = Money(amount=Decimal(1)) == Price(amount=Decimal(1))
    # then
    assert not equal


def test_value_eq_against_another_class_returns_not_implemented():
    # when
    result = Money.__eq__(Money(amount=Decimal(1)), Price(amount=Decimal(1)))
    # then
    assert result is NotImplemented


@pytest.mark.parametrize(
    ("smaller", "larger"),
    [
        (Money(amount=Decimal(1)), Money(amount=Decimal(2))),
        (Money(amount=Decimal(1), currency="EUR"), Money(amount=Decimal(1), currency="USD")),
    ],
    ids=["first-field", "second-field-breaks-tie"],
)
def test_value_order_compares_the_field_tuples(smaller, larger):
    # when
    ordered = smaller < larger
    # then
    assert ordered


def test_value_order_against_another_class_raises_type_error():
    # given
    money, price = Money(amount=Decimal(1)), Price(amount=Decimal(2))
    # when / then
    with pytest.raises(TypeError):
        _ = money < price  # type: ignore[operator]


@pytest.mark.parametrize(
    ("compare", "left", "right", "expected"),
    [
        (operator.lt, Money(amount=Decimal(1)), Money(amount=Decimal(1)), False),
        (operator.lt, Money(amount=Decimal(1)), Money(amount=Decimal(2)), True),
        (operator.lt, Money(amount=Decimal(2)), Money(amount=Decimal(1)), False),
        (operator.le, Money(amount=Decimal(1)), Money(amount=Decimal(1)), True),
        (operator.le, Money(amount=Decimal(1)), Money(amount=Decimal(2)), True),
        (operator.le, Money(amount=Decimal(2)), Money(amount=Decimal(1)), False),
        (operator.gt, Money(amount=Decimal(1)), Money(amount=Decimal(1)), False),
        (operator.gt, Money(amount=Decimal(1)), Money(amount=Decimal(2)), False),
        (operator.gt, Money(amount=Decimal(2)), Money(amount=Decimal(1)), True),
        (operator.ge, Money(amount=Decimal(1)), Money(amount=Decimal(1)), True),
        (operator.ge, Money(amount=Decimal(1)), Money(amount=Decimal(2)), False),
        (operator.ge, Money(amount=Decimal(2)), Money(amount=Decimal(1)), True),
    ],
    ids=[
        "lt-equal",
        "lt-smaller",
        "lt-larger",
        "le-equal",
        "le-smaller",
        "le-larger",
        "gt-equal",
        "gt-smaller",
        "gt-larger",
        "ge-equal",
        "ge-smaller",
        "ge-larger",
    ],
)
def test_value_comparison_operator_compares_the_field_tuples(compare, left, right, expected):
    # when
    result = compare(left, right)
    # then
    assert result is expected


@pytest.mark.parametrize(
    "compare",
    [operator.lt, operator.le, operator.gt, operator.ge],
    ids=["lt", "le", "gt", "ge"],
)
def test_value_comparison_operator_against_another_class_raises_type_error(compare):
    # given
    money, price = Money(amount=Decimal(1)), Price(amount=Decimal(1))
    # when / then
    with pytest.raises(TypeError):
        compare(money, price)


def test_value_order_follows_declaration_order_not_name_order():
    # given: by name (major, patch) the left is smaller; by declaration (patch, major) larger
    left, right = Version(major=1, patch=9), Version(major=2, patch=0)
    # when
    ordered = left < right
    # then
    assert ordered is False


def test_value_repr_follows_declaration_order():
    # when
    text = repr(Version(major=1, patch=9))
    # then
    assert text == "Version(patch=9, major=1)"


def test_value_repr_names_class_and_fields_in_order():
    # when
    text = repr(Money(amount=Decimal(1)))
    # then
    assert text == "Money(amount=Decimal('1'), currency='KRW')"


# --------------------------------------------------------------------------- immutability


def test_value_field_assignment_raises_usage_error():
    # given
    money = Money(amount=Decimal(1))
    # when / then
    with pytest.raises(UsageError) as raised:
        money.amount = Decimal(2)  # type: ignore[misc]
    assert (raised.value.entity, raised.value.field) == (Money, "amount")


def test_value_object_setattr_goes_through_col_set_and_raises_usage_error():
    # given
    money = Money(amount=Decimal(1))
    # when / then
    with pytest.raises(UsageError) as raised:
        object.__setattr__(money, "amount", Decimal(2))
    assert (raised.value.entity, raised.value.field) == (Money, "amount")


def test_value_field_deletion_raises_usage_error():
    # given
    money = Money(amount=Decimal(1))
    # when / then
    with pytest.raises(UsageError) as raised:
        del money.amount  # type: ignore[misc]
    assert (raised.value.entity, raised.value.field) == (Money, "amount")


@pytest.mark.parametrize("delete", [delattr, object.__delattr__], ids=["delattr", "object"])
def test_value_field_deletion_message_says_deleted_not_assigned(delete):
    # given
    money = Money(amount=Decimal(1))
    # when / then
    with pytest.raises(UsageError) as raised:
        delete(money, "amount")
    assert ("deleted" in str(raised.value), "assigned" in str(raised.value)) == (True, False)


def test_value_object_delattr_goes_through_col_delete_and_raises_usage_error():
    # given
    money = Money(amount=Decimal(1))
    # when / then
    with pytest.raises(UsageError) as raised:
        object.__delattr__(money, "amount")
    assert (raised.value.entity, raised.value.field) == (Money, "amount")


def test_value_new_attribute_raises_usage_error():
    # given
    money = Money(amount=Decimal(1))
    # when / then
    with pytest.raises(UsageError) as raised:
        money.note = "x"  # type: ignore[attr-defined]
    assert (raised.value.entity, raised.value.field) == (Money, "note")


# --------------------------------------------------------------------------- malformed declarations


def test_value_annotation_not_col_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_with_annotation_not_col()
    assert (raised.value.entity.__name__, raised.value.field) == ("NotCol", "amount")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "annotation",
    [
        "Col[typing.Annotated[Later, 7] | None]",
        "Col[typing.Optional[typing.Annotated[Later, 7]]]",
        "Col[typing.Annotated[typing.Annotated[Later, 1], 2]]",
    ],
    ids=["union", "optional", "nested-annotated"],
)
def test_value_with_col_not_evaluated_at_creation_raises_usage_error_naming_the_name(annotation):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_in_fresh_module("Box", f"inner: {annotation}")
    assert (raised.value.entity.__name__, raised.value.field) == ("Box", "inner")  # type: ignore[union-attr]
    assert "could not be evaluated when the class was created: `Later` is not defined yet" in str(
        raised.value
    )


@pytest.mark.parametrize(
    "annotation",
    [
        "Col[typing.Annotated[Later, 7] | None]",
        "Col[typing.Optional[typing.Annotated[Later, 7]]]",
        "Col[typing.Annotated[typing.Annotated[Later, 1], 2]]",
    ],
    ids=["union", "optional", "nested-annotated"],
)
def test_value_with_col_not_evaluated_at_creation_hint_says_define_the_name_first(annotation):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_in_fresh_module("Box", f"inner: {annotation}")
    assert "define `Later` before the class" in str(raised.value.hint)


def test_value_col_of_a_missing_attribute_of_a_bound_module_raises_usage_error():
    """``Col[models.Money]`` while ``models`` is bound but has no ``Money`` yet: a ``UsageError``
    naming the attribute, not a raw ``AttributeError``."""
    # when / then
    with pytest.raises(UsageError, match="`Missing` is not defined yet") as raised:
        declare_in_fresh_module("Box", "inner: Col[typing.Missing]")
    assert (raised.value.entity.__name__, raised.value.field) == ("Box", "inner")  # type: ignore[union-attr]


def test_value_with_later_name_in_a_form_python_evaluates_in_part_is_declared():
    # when
    box = declare_in_fresh_module("Box", "inner: Col[Annotated[Later | None, 7]]").get("Box")
    # then
    assert box(inner=None).inner is None


def test_value_annotated_with_an_undefined_name_not_in_col_says_not_col():
    # when / then
    with pytest.raises(UsageError, match=r"is annotated Later, not Col\[\.\.\.\]"):
        declare_in_fresh_module("Box", "inner: Later")


@pytest.mark.parametrize(
    "make",
    [
        lambda: pk(),
        lambda: fk(lambda: Order),
        lambda: parent_fk(lambda: Order),
        lambda: embedded(prefix="p_"),
        lambda: version_column(),
    ],
    ids=["pk", "fk", "parent_fk", "embedded", "version_column"],
)
def test_value_field_with_specifier_other_than_column_raises_usage_error(make):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_with_specifier(make)
    assert (raised.value.entity.__name__, raised.value.field) == ("WithSpecifier", "amount")  # type: ignore[union-attr]


def test_value_column_with_server_default_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_with_server_default()
    assert (raised.value.entity.__name__, raised.value.field) == ("ServerStamped", "stamped")  # type: ignore[union-attr]


def test_value_with_a_unique_field_raises_usage_error():
    # when
    with pytest.raises(UsageError, match=r"Code\.text has unique=True, which a value") as raised:
        declare_value_with_a_unique_field()
    # then
    assert "a column of the entity" in str(raised.value)


def test_value_decorated_twice_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_decorated_twice()
    assert raised.value.entity.__name__ == "Twice"  # type: ignore[union-attr]


def test_value_decorated_twice_message_says_twice():
    # when / then
    with pytest.raises(UsageError, match="twice"):
        declare_value_decorated_twice()


def test_value_subclass_of_value_raises_usage_error():
    # when / then
    with pytest.raises(UsageError):
        declare_value_subclass()


def test_value_plain_subclass_of_value_raises_usage_error_naming_the_value():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_plain_subclass_of_value()
    assert raised.value.entity is Money


@pytest.mark.parametrize(
    "member",
    [
        "__init__",
        "__eq__",
        "__lt__",
        "__setattr__",
        "__match_args__",
        "__signature__",
        "__slots__",
    ],
)
def test_value_defining_a_generated_member_raises_usage_error(member):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_defining(member)
    assert raised.value.entity.__name__ == "Defining"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "member",
    [
        "__init__",
        "__eq__",
        "__lt__",
        "__setattr__",
        "__match_args__",
        "__signature__",
        "__slots__",
    ],
)
def test_value_defining_a_generated_member_message_names_it(member):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_defining(member)
    assert member in str(raised.value)


def test_value_keeps_a_repr_the_class_defines():
    # given
    shown = declare_value_with_own_repr()
    # when
    text = repr(shown(amount=Decimal(1)))
    # then
    assert text == "Shown!"


def test_value_defining_post_init_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_with_post_init()
    assert raised.value.entity.__name__ == "Checked"  # type: ignore[union-attr]
    assert "__post_init__" in str(raised.value)


def test_value_inheriting_post_init_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_inheriting_post_init()
    assert raised.value.entity.__name__ == "Checked"  # type: ignore[union-attr]
    assert "inherits __post_init__ from Checking" in str(raised.value)


def test_value_plain_default_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_with_plain_default()
    assert (raised.value.entity.__name__, raised.value.field) == ("PlainDefault", "amount")  # type: ignore[union-attr]


def test_value_col_without_annotation_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_with_unannotated_col()
    assert (raised.value.entity.__name__, raised.value.field) == ("Unannotated", "x")  # type: ignore[union-attr]


@pytest.mark.parametrize("default", [[], {}], ids=["list", "dict"])
def test_value_unhashable_default_raises_usage_error(default):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_with_default(default)
    assert (raised.value.entity.__name__, raised.value.field) == ("WithDefault", "items")  # type: ignore[union-attr]


def test_value_inheriting_fields_from_a_plain_base_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match="a value's fields are declared on the value itself"):
        declare_value_inheriting_fields()


def test_value_in_module_with_string_annotations_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_with_string_annotations()
    assert (raised.value.entity.__name__, raised.value.field) == ("Stringly", "amount")  # type: ignore[union-attr]


def test_value_quoted_annotation_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_with_quoted_annotation()
    assert (raised.value.entity.__name__, raised.value.field) == ("Quoted", "a")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "declare",
    [declare_value_with_string_annotations, declare_value_with_quoted_annotation],
    ids=["future-import", "quoted"],
)
def test_value_string_annotation_message_names_both_causes(declare):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare()
    assert "quoted, or `from __future__ import annotations`" in str(raised.value)


@pytest.mark.parametrize(
    "annotation",
    [
        'typing.Annotated[int, "x"]',
        'list[typing.Annotated[int, "x"]]',
        "typing.Annotated[Later, 7]",
        'typing.Literal["a", "b"]',
        'typing.Annotated[typing.Literal["a"], "m"]',
    ],
    ids=["string-metadata", "nested-metadata", "later-name", "literal", "annotated-literal"],
)
def test_value_with_metadata_a_literal_or_a_later_name_inside_col_is_declared(annotation):
    # when
    box = declare_box(annotation).get("Box")
    # then
    assert box(inner=1).inner == 1


@pytest.mark.parametrize(
    "annotation",
    [
        '"Later"',
        '"Decimal"',
        'list["X"]',
        'Optional["Later"]',
        'typing.Annotated["Later", 7]',
        'typing.Annotated[typing.Annotated["Later", 1], 2]',
        'typing.Annotated[list["X"], 1]',
    ],
    ids=[
        "undefined",
        "defined",
        "nested",
        "optional",
        "annotated",
        "nested-annotated",
        "quote-inside-annotated-type",
    ],
)
def test_value_with_a_quoted_type_inside_col_raises_usage_error_at_decoration(annotation):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_box(annotation)
    assert (raised.value.entity.__name__, raised.value.field) == ("Box", "inner")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "annotation",
    [
        '"Later"',
        '"Decimal"',
        'list["X"]',
        'Optional["Later"]',
        'typing.Annotated["Later", 7]',
        'typing.Annotated[typing.Annotated["Later", 1], 2]',
        'typing.Annotated[list["X"], 1]',
    ],
    ids=[
        "undefined",
        "defined",
        "nested",
        "optional",
        "annotated",
        "nested-annotated",
        "quote-inside-annotated-type",
    ],
)
def test_value_with_a_quoted_type_inside_col_hint_says_remove_the_quotes(annotation):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_box(annotation)
    assert "remove the quotes" in str(raised.value.hint)
