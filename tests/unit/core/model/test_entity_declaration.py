"""Declaring an entity: ``class Order(Entity, table="orders", aggregate_root=True)`` (#9 B2).

The class keywords are ``table: str`` (required) and ``aggregate_root: bool = False``; Python
reports a missing or unknown keyword as ``TypeError``, Platina a wrong value as ``UsageError``.
Every other misuse of the declaration is a ``UsageError`` when the class is created (ADR-0003;
maintainer, 2026-11-30). Relations (``Rel`` / ``Owned``) are not supported yet in this part.
"""

import pytest

from platina import UsageError
from tests.support.entities import (
    Order,
    Tag,
    build_inside_source,
    call_entity_directly,
    declare_entity_after_a_quiet_base,
    declare_entity_class,
    declare_entity_defining,
    declare_entity_with_field,
    declare_entity_with_keywords,
    declare_entity_with_method,
    declare_entity_with_mixin,
    declare_entity_with_own_repr,
    declare_entity_with_relation,
    declare_entity_with_two_pks,
    declare_entity_with_unhashable_default,
    declare_entity_without_pk,
    declare_event_on_entity,
    declare_subclass_of_entity,
    declare_value_on_entity,
    layout_of,
    new_shown,
)
from tests.support.operations import untyped
from tests.support.string_declarations import declare_entity_with_string_annotations

RESERVED = ["ref", "where", "stub", "set", "delete"]

# --------------------------------------------------------------------------- class keywords


def test_entity_with_table_and_aggregate_root_is_declared():
    # when
    declared = declare_entity_with_keywords('table="keyed", aggregate_root=True')
    # then
    assert declared.__name__ == "Keyed"


def test_entity_without_table_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        declare_entity_class("NoTable", "name: Col[str]", bases="Entity")


def test_entity_with_unknown_keyword_raises_type_error():
    # when / then
    with pytest.raises(TypeError):
        declare_entity_with_keywords('table="keyed", kw_only=True')


@pytest.mark.parametrize(
    "keywords",
    [
        "table=1",
        'table=""',
        'table="keyed", aggregate_root="yes"',
        'table="keyed", aggregate_root=1',
    ],
    ids=["table-not-str", "table-empty", "aggregate-root-str", "aggregate-root-int"],
)
def test_entity_with_wrong_keyword_value_raises_usage_error(keywords):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_keywords(keywords)
    assert raised.value.entity.__name__ == "Keyed"  # type: ignore[union-attr]


# --------------------------------------------------------------------------- bases


@pytest.mark.parametrize(
    "bases",
    ['Mixin, Entity, table="things"', 'Entity, Mixin, table="things"'],
    ids=["mixin-first", "mixin-after"],
)
def test_entity_with_a_mixin_base_raises_usage_error(bases):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_mixin(bases)
    assert raised.value.entity.__name__ == "Mixed"  # type: ignore[union-attr]


def test_class_deriving_from_entity_and_a_value_raises_usage_error():
    """Which rule reports it (the entity's base rule, or the value's own subclass rule, which
    fires first today) is not pinned."""
    # when / then
    with pytest.raises(UsageError):
        declare_entity_with_mixin('Entity, Money, table="things"')


def test_entity_subclass_of_an_entity_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match="derives from Order") as raised:
        declare_subclass_of_entity()
    assert raised.value.entity.__name__ == "SpecialOrder"  # type: ignore[union-attr]


def test_entity_after_a_base_that_skips_entity_s_init_subclass_raises_usage_error_when_built():
    """``Quiet.__init_subclass__`` does not call ``super()``, so the class is created without
    ``Entity``'s checks; the base rule then fires on first use."""
    # given
    muted = declare_entity_after_a_quiet_base()
    # when / then
    with pytest.raises(UsageError, match="derives from Quiet, Entity") as raised:
        build_inside_source(lambda: muted(name="x"))
    assert raised.value.entity is muted


def test_value_decorator_on_an_entity_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_value_on_entity()
    assert raised.value.entity.__name__ == "Decorated"  # type: ignore[union-attr]


def test_event_decorator_on_an_entity_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_event_on_entity()
    assert raised.value.entity.__name__ == "Decorated"  # type: ignore[union-attr]


def test_entity_called_directly_raises_usage_error():
    # when / then
    with pytest.raises(UsageError):
        call_entity_directly()


# --------------------------------------------------------------------------- reserved names


@pytest.mark.parametrize("name", RESERVED)
def test_entity_field_with_reserved_name_raises_usage_error(name):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field(f"{name}: Col[int] = column()")
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", name)  # type: ignore[union-attr]


@pytest.mark.parametrize("name", RESERVED)
def test_entity_bare_annotation_with_reserved_name_raises_usage_error(name):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field(f"{name}: Col[int]")
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", name)  # type: ignore[union-attr]


@pytest.mark.parametrize("name", RESERVED)
def test_entity_method_with_reserved_name_raises_usage_error(name):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_method(name)
    assert (raised.value.entity.__name__, raised.value.field) == ("Defining", name)  # type: ignore[union-attr]


# --------------------------------------------------------------------------- annotations


@pytest.mark.parametrize(
    "line",
    ["amount: Decimal", "amount: ClassVar[int] = 0", "amount: Decimal = column()"],
    ids=["plain", "classvar", "plain-with-column"],
)
def test_entity_annotation_not_col_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "line",
    ["amount: Rel[Order]", "amount: Owned[list[Order]]"],
    ids=["rel", "owned"],
)
def test_entity_relation_annotation_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_relation(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "line",
    ["amount: Rel[Order]", "amount: Owned[list[Order]]"],
    ids=["rel", "owned"],
)
def test_entity_relation_annotation_message_says_relations_are_not_supported_yet(line):
    # when / then
    with pytest.raises(UsageError, match=r"relations\b.* not supported yet"):
        declare_entity_with_relation(line)


def test_entity_annotation_not_col_nor_a_relation_message_has_no_relations_note():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field("x: int")
    assert "relations" not in raised.value.args[0]


def test_entity_in_module_with_string_annotations_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_string_annotations()
    assert raised.value.entity.__name__ == "Stringly"  # type: ignore[union-attr]


def test_entity_quoted_annotation_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field('amount: "Col[int]"')
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]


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
def test_entity_quoted_type_inside_col_raises_usage_error(annotation):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field(f"amount: Col[{annotation}]")
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]
    assert "quotes a type" in str(raised.value)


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
def test_entity_with_metadata_a_literal_or_a_later_name_inside_col_is_declared(annotation):
    # when
    declared = declare_entity_with_field(f"amount: Col[{annotation}]")
    # then
    assert repr(untyped(declared).amount) == "<Column Fielded.amount>"


@pytest.mark.parametrize(
    "annotation",
    [
        "Col[typing.Annotated[Later, 7] | None]",
        "Col[typing.Optional[typing.Annotated[Later, 7]]]",
        "Col[typing.Annotated[typing.Annotated[Later, 1], 2]]",
    ],
    ids=["union", "optional", "nested-annotated"],
)
def test_entity_with_col_not_evaluated_at_creation_raises_usage_error_naming_the_name(annotation):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field(f"amount: {annotation}")
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]
    assert "could not be evaluated when the class was created: `Later` is not defined yet" in str(
        raised.value
    )


def test_entity_col_without_annotation_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field("amount = column()")
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]


# --------------------------------------------------------------------------- defaults


def test_entity_plain_default_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field("amount: Col[int] = 1")
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "amount")  # type: ignore[union-attr]


@pytest.mark.parametrize("default", [[], {}], ids=["list", "dict"])
def test_entity_unhashable_default_raises_usage_error(default):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_unhashable_default(default)
    assert (raised.value.entity.__name__, raised.value.field) == ("WithDefault", "items")  # type: ignore[union-attr]


def test_entity_column_with_default_and_server_default_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_field(
            "stamped: Col[datetime] = column(default=None, server_default=server_now())"
        )
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "stamped")  # type: ignore[union-attr]


# --------------------------------------------------------------------------- generated members


@pytest.mark.parametrize(
    "member",
    ["__init__", "__eq__", "__hash__", "__setattr__", "__delattr__", "__slots__"],
)
def test_entity_defining_a_generated_member_raises_usage_error(member):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_defining(member)
    assert raised.value.entity.__name__ == "Defining"  # type: ignore[union-attr]


def test_entity_defining_post_init_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_defining("__post_init__")
    assert raised.value.entity.__name__ == "Defining"  # type: ignore[union-attr]


def test_entity_keeps_a_repr_the_class_defines():
    # given
    shown = declare_entity_with_own_repr()
    # when
    text = repr(new_shown(shown))
    # then
    assert text == "Shown!"


# --------------------------------------------------------------------------- primary key


def test_entity_without_pk_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_without_pk()
    assert raised.value.entity.__name__ == "NoKey"  # type: ignore[union-attr]


def test_entity_with_two_pks_raises_usage_error():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_entity_with_two_pks()
    assert raised.value.entity.__name__ == "TwoKeys"  # type: ignore[union-attr]


# --------------------------------------------------------------------------- layout


def test_entity_layout_records_the_table():
    # when
    layout = layout_of(Order)
    # then
    assert layout.table == "orders"


def test_entity_layout_records_aggregate_root():
    # when
    layout = layout_of(Order)
    # then
    assert layout.aggregate_root is True


def test_entity_layout_aggregate_root_defaults_to_false():
    # when
    layout = layout_of(Tag)
    # then
    assert layout.aggregate_root is False
