"""``@event`` declaration rules that follow ``@value``'s (maintainer, 2026-11-30; design 4.2).

Subclassing an event, a field inherited from a plain base, ``@event`` applied twice, string or
quoted annotations, a non-``Col`` annotation, members ``@event`` generates, and ``__post_init__``
(own or inherited) are each a ``UsageError`` when the class is declared.
"""

import pytest

from platina import UsageError
from tests.support.events import (
    declare_event_decorated_twice,
    declare_event_defining,
    declare_event_inheriting_field,
    declare_event_inheriting_post_init,
    declare_event_subclass,
    declare_event_with_field,
    declare_event_with_post_init,
    declare_plain_subclass_of_event,
)
from tests.support.operations import untyped
from tests.support.string_declarations import declare_event_with_string_annotations


def test_event_subclass_of_event_raises_usage_error():
    # when / then
    with pytest.raises(UsageError):
        declare_event_subclass()


def test_event_plain_subclass_of_event_raises_usage_error():
    # when / then
    with pytest.raises(UsageError):
        declare_plain_subclass_of_event()


def test_event_inheriting_a_field_from_a_plain_base_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match=r"inherits the field Base\.amount") as raised:
        declare_event_inheriting_field()
    assert raised.value.entity.__name__ == "Sub"  # type: ignore[union-attr]


def test_event_decorator_applied_twice_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match="twice") as raised:
        declare_event_decorated_twice()
    assert raised.value.entity.__name__ == "Twice"  # type: ignore[union-attr]


def test_event_in_module_with_string_annotations_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_with_string_annotations()
    assert (raised.value.entity.__name__, raised.value.field) == ("Stringly", "amount")  # type: ignore[union-attr]


def test_event_quoted_annotation_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_with_field('amount: "Col[Decimal]"')
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]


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
def test_event_with_metadata_a_literal_or_a_later_name_inside_col_is_declared(annotation):
    # when
    declared = declare_event_with_field(f"amount: Col[{annotation}]")
    # then
    assert repr(untyped(declared).amount) == "<Column Fielded.amount>"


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
def test_event_quoted_type_inside_col_raises_usage_error(annotation):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_with_field(f"amount: Col[{annotation}]")
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]
    assert "quotes a type" in str(raised.value)


@pytest.mark.parametrize(
    "line",
    ["amount: Decimal", "amount: ClassVar[int]"],
    ids=["plain", "classvar"],
)
def test_event_annotation_not_col_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_with_field(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "member",
    ["__init__", "__eq__", "__hash__", "__setattr__", "__delattr__", "__slots__"],
)
def test_event_defining_a_generated_member_raises_usage_error(member):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_defining(member)
    assert raised.value.entity.__name__ == "Defining"  # type: ignore[union-attr]


def test_event_defining_post_init_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_with_post_init()
    assert raised.value.entity.__name__ == "Checked"  # type: ignore[union-attr]


def test_event_inheriting_post_init_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_inheriting_post_init()
    assert raised.value.entity.__name__ == "Checked"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "annotation",
    [
        "Col[typing.Annotated[Later, 7] | None]",
        "Col[typing.Optional[typing.Annotated[Later, 7]]]",
        "Col[typing.Annotated[typing.Annotated[Later, 1], 2]]",
    ],
    ids=["union", "optional", "nested-annotated"],
)
def test_event_with_col_not_evaluated_at_creation_raises_usage_error_naming_the_name(annotation):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_with_field(f"amount: {annotation}")
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]
    assert "could not be evaluated when the class was created: `Later` is not defined yet" in str(
        raised.value
    )
