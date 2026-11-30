"""Declaring relations on an entity: ``Rel[...]`` / ``Owned[...]`` with ``many_to_one``,
``one_to_many`` and ``owns_many`` (#9 part C2, maintainer 2026-11-30).

An entity accepts ``Rel[T] = many_to_one(...)``, ``Rel[T | None] = many_to_one(...)``,
``Rel[list[E]] = one_to_many(...)`` and ``Owned[list[E]] = owns_many(...)``. Every other pairing
of annotation and specifier, a bare relation annotation, a shape other than exactly ``list[E]``
for a collection, a ``many_to_one`` whose type holds a list (through ``| None`` or
``Annotated`` too), a quoted type, an annotation Python cannot evaluate when the class is created,
a relation bound to two names, a relation specifier without an annotation, an element or a target
that is not exactly one entity name (``Rel[E]`` / ``Rel[E | None]``, ``list[E]``: no union,
``Annotated`` or nested list), and an evaluated element or target that is not an entity class or
is ``Entity`` itself are ``UsageError``s
naming the entity and the field, and the message says which rule it broke; the first field in
declaration order that breaks one is reported. A child or target defined after the class is fine:
whether that name is an entity is left to the call and to seal. ``@value``
and ``@event`` have no relations. Whether a relation fits its target (the right fk, nullability,
an fk at all) is seal's (part E).
"""

import pytest

from platina import OwnedRelation, Relation, RelColumn, UsageError
from tests.support.relations import (
    declare_event_with_relation,
    declare_holder,
    declare_value_with_relation,
)

# --------------------------------------------------------------------------- accepted


@pytest.mark.parametrize(
    ("line", "name", "kind"),
    [
        ("user: Rel[User] = many_to_one(via=lambda: Holder.user_id)", "user", RelColumn),
        (
            "maybe_user: Rel[User | None] = many_to_one(via=lambda: Holder.maybe_user_id)",
            "maybe_user",
            RelColumn,
        ),
        ("notes: Rel[list[Note]] = one_to_many(lambda: Note.holder_id)", "notes", Relation),
        (
            "children: Owned[list[Child]] = owns_many(lambda: Child.holder_id, "
            "order_by=lambda: Child.position)",
            "children",
            OwnedRelation,
        ),
    ],
    ids=["many-to-one", "nullable-many-to-one", "one-to-many", "owns-many"],
)
def test_entity_relation_is_declared(line, name, kind):
    # when
    declared = declare_holder(line)
    # then
    assert isinstance(getattr(declared, name), kind)


@pytest.mark.parametrize(
    ("line", "name", "kind"),
    [
        (
            "children: Owned[list[Child]] = owns_many(lambda: Child.holder_id)",
            "children",
            OwnedRelation,
        ),
        ("notes: Rel[list[Note]] = one_to_many(lambda: Note.holder_id)", "notes", Relation),
        ("later: Rel[Later] = many_to_one(via=lambda: Holder.later_id)", "later", RelColumn),
        ("later: Rel[Later | None] = many_to_one(via=lambda: Holder.later_id)", "later", RelColumn),
        (
            "later: Rel[typing.Optional[Later]] = many_to_one(via=lambda: Holder.later_id)",
            "later",
            RelColumn,
        ),
        ("later: Rel[None | Later] = many_to_one(via=lambda: Holder.later_id)", "later", RelColumn),
        (
            "later: Rel[Later | None | None] = many_to_one(via=lambda: Holder.later_id)",
            "later",
            RelColumn,
        ),
        ("later: Rel[models.Later] = many_to_one(via=lambda: Holder.later_id)", "later", RelColumn),
        (
            "later: Rel[models.Later | None] = many_to_one(via=lambda: Holder.later_id)",
            "later",
            RelColumn,
        ),
        (
            "later: Owned[list[models.Later]] = owns_many(lambda: Child.holder_id)",
            "later",
            OwnedRelation,
        ),
    ],
    ids=[
        "owned-child",
        "one-to-many-target",
        "many-to-one-target",
        "nullable-target",
        "optional",
        "none-first",
        "none-twice",
        "dotted",
        "dotted-nullable",
        "dotted-owned",
    ],
)
def test_entity_relation_to_a_class_defined_after_it_is_declared(line, name, kind):
    """``Child``, ``Note`` and ``Later`` are defined after ``Holder``: ``annotationlib`` keeps
    ``Rel`` / ``Owned`` as the origin of the annotation (measured)."""
    # when
    declared = declare_holder(line)
    # then
    assert isinstance(getattr(declared, name), kind)


# --------------------------------------------------------------------------- annotation and specifier


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("user: Rel[User]", "user"),
        ("children: Owned[list[Child]]", "children"),
        ("notes: Rel[list[Note]]", "notes"),
    ],
    ids=["rel", "owned", "rel-list"],
)
def test_entity_bare_relation_annotation_raises_usage_error(line, name):
    # when / then
    with pytest.raises(UsageError, match="no relation specifier") as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", name)  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "line",
    [
        "rel: Rel[User] = column()",
        "rel: Rel[User] = fk(lambda: User)",
        "rel: Rel[User] = pk()",
        'rel: Rel[User] = embedded(prefix="p_")',
        "rel: Rel[User] = version_column()",
        "rel: Rel[User] = parent_fk(lambda: User)",
        "rel: Owned[list[Child]] = column()",
        "rel: Owned[list[Child]] = parent_fk(lambda: User)",
    ],
    ids=[
        "rel-column",
        "rel-fk",
        "rel-pk",
        "rel-embedded",
        "rel-version-column",
        "rel-parent-fk",
        "owned-column",
        "owned-parent-fk",
    ],
)
def test_entity_relation_annotation_with_a_column_specifier_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError, match="a column specifier") as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "line",
    [
        "amount: Col[int] = many_to_one(via=lambda: Holder.user_id)",
        "amount: Col[int] = one_to_many(lambda: Note.holder_id)",
        "amount: Col[int] = owns_many(lambda: Child.holder_id)",
    ],
    ids=["many-to-one", "one-to-many", "owns-many"],
)
def test_entity_col_annotation_with_a_relation_specifier_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError, match="a relation specifier") as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "amount")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("line", "fragment"),
    [
        (
            "rel: Rel[list[Child]] = owns_many(lambda: Child.holder_id)",
            r"declared with owns_many\(",
        ),
        (
            "rel: Owned[list[Note]] = one_to_many(lambda: Note.holder_id)",
            r"declared with one_to_many\(",
        ),
        (
            "rel: Owned[User] = many_to_one(via=lambda: Holder.user_id)",
            r"declared with many_to_one\(",
        ),
    ],
    ids=["owns-many-under-rel", "one-to-many-under-owned", "many-to-one-under-owned"],
)
def test_entity_relation_specifier_under_the_other_relation_annotation_raises_usage_error(
    line, fragment
):
    # when / then
    with pytest.raises(UsageError, match=fragment) as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]


# --------------------------------------------------------------------------- shape


@pytest.mark.parametrize(
    "line",
    [
        "rel: Owned[Child] = owns_many(lambda: Child.holder_id)",
        "rel: Owned[list[Child] | None] = owns_many(lambda: Child.holder_id)",
        "rel: Owned[list[Child, Child]] = owns_many(lambda: Child.holder_id)",
        "rel: Rel[Sequence[Note]] = one_to_many(lambda: Note.holder_id)",
        "rel: Rel[tuple[Note, ...]] = one_to_many(lambda: Note.holder_id)",
        "rel: Rel[Note] = one_to_many(lambda: Note.holder_id)",
        "rel: Rel[list[Note, Note]] = one_to_many(lambda: Note.holder_id)",
        "rel: Owned[list[Child | Note]] = owns_many(lambda: Child.holder_id)",
        "rel: Owned[list[typing.Annotated[Child, 1]]] = owns_many(lambda: Child.holder_id)",
        "rel: Owned[list[list[Child]]] = owns_many(lambda: Child.holder_id)",
        "rel: Rel[list[Note | None]] = one_to_many(lambda: Note.holder_id)",
        "rel: Rel[list[User | Money]] = one_to_many(lambda: Note.holder_id)",
        "rel: Owned[typing.List[Child]] = owns_many(lambda: Child.holder_id)",
        "rel: Rel[typing.List[Note]] = one_to_many(lambda: Note.holder_id)",
    ],
    ids=[
        "owned-without-list",
        "owned-nullable-list",
        "owned-list-of-two",
        "one-to-many-sequence",
        "one-to-many-tuple",
        "one-to-many-without-list",
        "one-to-many-list-of-two",
        "owned-union-element",
        "owned-annotated-element",
        "owned-nested-list",
        "one-to-many-nullable-element",
        "one-to-many-evaluated-union-element",
        "owned-typing-list",
        "one-to-many-typing-list",
    ],
)
def test_entity_collection_relation_not_exactly_a_list_of_one_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError, match="takes exactly") as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "annotation",
    ["Rel[list[User]]", "Rel[list[User] | None]", "Rel[typing.Annotated[list[User], 1]]"],
    ids=["list", "nullable-list", "annotated-list"],
)
def test_entity_many_to_one_under_a_list_raises_usage_error(annotation):
    # when / then
    with pytest.raises(UsageError, match="is one row") as raised:
        declare_holder(f"rel: {annotation} = many_to_one(via=lambda: Holder.user_id)")
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "annotation",
    [
        "Rel[User | Note]",
        "Rel[typing.Annotated[User, 1]]",
        "Rel[User | Note | None]",
        "Rel[User | Money]",
        "Rel[typing.Annotated[User, 1] | None]",
    ],
    ids=["union", "annotated", "union-with-none", "evaluated-union", "evaluated-annotated-or-none"],
)
def test_entity_many_to_one_not_exactly_one_entity_or_none_raises_usage_error(annotation):
    # when / then
    with pytest.raises(UsageError, match=r"takes exactly Rel\[E\] or Rel\[E \| None\]") as raised:
        declare_holder(f"rel: {annotation} = many_to_one(via=lambda: Holder.user_id)")
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "line",
    [
        "rel: Rel[int] = many_to_one(via=lambda: Holder.later_id)",
        "rel: Rel[None] = many_to_one(via=lambda: Holder.user_id)",
        "rel: Rel[Money | None] = many_to_one(via=lambda: Holder.maybe_user_id)",
        "rel: Owned[list[object]] = owns_many(lambda: Child.holder_id)",
        "rel: Owned[list[int]] = owns_many(lambda: Child.holder_id)",
        "rel: Rel[list[Money]] = one_to_many(lambda: Note.holder_id)",
    ],
    ids=["int", "none", "value-class", "object", "owned-int", "one-to-many-value-class"],
)
def test_entity_relation_to_a_class_that_is_not_an_entity_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError, match="is not an entity class") as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "line",
    [
        "rel: Rel[Entity] = many_to_one(via=lambda: Holder.user_id)",
        "rel: Owned[list[Entity]] = owns_many(lambda: Child.holder_id)",
        "rel: Rel[list[Entity]] = one_to_many(lambda: Note.holder_id)",
    ],
    ids=["many-to-one", "owned", "one-to-many"],
)
def test_entity_relation_to_the_entity_base_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError, match="Entity is the base of entities") as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]


# --------------------------------------------------------------------------- annotation forms


@pytest.mark.parametrize(
    "line",
    [
        'rel: Rel["User"] = many_to_one(via=lambda: Holder.user_id)',
        'rel: Owned[list["Child"]] = owns_many(lambda: Child.holder_id)',
        'rel: Rel[list["Note"]] = one_to_many(lambda: Note.holder_id)',
    ],
    ids=["rel", "owned", "rel-list"],
)
def test_entity_quoted_type_inside_a_relation_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError, match="quotes a type") as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "annotation",
    [
        "Rel[typing.Annotated[Later, 7] | None]",
        "Rel[typing.Optional[typing.Annotated[Later, 7]]]",
    ],
    ids=["union", "optional"],
)
def test_entity_relation_not_evaluated_at_creation_raises_usage_error_naming_the_name(annotation):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_holder(f"rel: {annotation} = many_to_one(via=lambda: Holder.later_id)")
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]
    assert "could not be evaluated when the class was created: `Later` is not defined yet" in str(
        raised.value
    )


@pytest.mark.parametrize(
    ("line", "suggested"),
    [
        (
            "rel: Rel[typing.Annotated[Later, 7] | None] = many_to_one(via=lambda: Holder.later_id)",
            "`Rel[Later]` or `Rel[Later | None]`",
        ),
        (
            "rel: Owned[list[typing.Annotated[Later, 7] | None]] = owns_many("
            "lambda: Child.holder_id)",
            "`Owned[list[Later]]`",
        ),
    ],
    ids=["rel", "owned"],
)
def test_entity_relation_not_evaluated_at_creation_hint_uses_the_annotation_s_wrapper(
    line, suggested
):
    # when / then
    with pytest.raises(UsageError, match="could not be evaluated") as raised:
        declare_holder(line)
    assert suggested in str(raised.value.hint)


def test_entity_relation_bound_to_two_names_raises_usage_error_naming_the_second_name():
    # when / then
    with pytest.raises(UsageError, match="reuses") as raised:
        declare_holder(
            "a: Rel[User]",
            "b: Rel[User]",
            "a = b = many_to_one(via=lambda: Holder.user_id)",
        )
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "b")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "line",
    [
        "rel = owns_many(lambda: Child.holder_id)",
        "rel = one_to_many(lambda: Note.holder_id)",
        "rel = many_to_one(via=lambda: Holder.user_id)",
    ],
    ids=["owns-many", "one-to-many", "many-to-one"],
)
def test_entity_relation_specifier_without_annotation_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError, match="without an annotation") as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]


@pytest.mark.parametrize("annotation", ["`rel: Rel[...]`", "`rel: Owned[list[...]]`"])
def test_entity_relation_specifier_without_annotation_hint_names_the_relation_annotation(
    annotation,
):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_holder("rel = owns_many(lambda: Child.holder_id)")
    assert annotation in str(raised.value.hint)


def test_entity_relation_specifier_without_annotation_hint_does_not_suggest_col():
    # when / then
    with pytest.raises(UsageError) as raised:
        declare_holder("rel = many_to_one(via=lambda: Holder.user_id)")
    assert "Col[" not in str(raised.value.hint)


# --------------------------------------------------------------------------- error order


def test_entity_col_mistake_declared_before_a_relation_mistake_is_the_one_reported():
    # when / then
    with pytest.raises(UsageError, match="plain default") as raised:
        declare_holder("amount: Col[int] = 5", "u: Rel[User]")
    assert raised.value.field == "amount"


def test_entity_relation_mistake_declared_before_a_col_mistake_is_the_one_reported():
    # when / then
    with pytest.raises(UsageError, match="no relation specifier") as raised:
        declare_holder("u: Rel[User]", "amount: Col[int] = 5")
    assert raised.value.field == "u"


# --------------------------------------------------------------------------- values and events


@pytest.mark.parametrize(
    "declare",
    [declare_value_with_relation, declare_event_with_relation],
    ids=["value", "event"],
)
@pytest.mark.parametrize(
    "line",
    [
        "user: Rel[User] = many_to_one(via=lambda: Fielded.amount)",
        "user: Rel[User]",
        "user: Owned[list[User]] = owns_many(lambda: User.id)",
    ],
    ids=["rel", "bare-rel", "owned"],
)
def test_record_relation_annotation_raises_usage_error(declare, line):
    # when / then
    with pytest.raises(UsageError) as raised:
        declare(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "user")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("declare", "kind"),
    [(declare_value_with_relation, "value"), (declare_event_with_relation, "event")],
    ids=["value", "event"],
)
def test_record_relation_annotation_message_says_it_has_no_relations(declare, kind):
    # when / then
    with pytest.raises(UsageError, match=f"an? {kind} has no relations"):
        declare("user: Rel[User] = many_to_one(via=lambda: Fielded.amount)")


@pytest.mark.parametrize(
    "line",
    [
        "user: Col[int] = many_to_one(via=lambda: Fielded.amount)",
        "user: Col[int] = owns_many(lambda: User.id)",
    ],
    ids=["many-to-one", "owns-many"],
)
def test_event_col_with_a_relation_specifier_raises_usage_error(line):
    """An event's field takes no specifier at all, so the message is the specifier rule's."""
    # when / then
    with pytest.raises(UsageError, match="which an event's field cannot have") as raised:
        declare_event_with_relation(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "user")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "line",
    [
        "user: Col[int] = many_to_one(via=lambda: Fielded.amount)",
        "user: Col[int] = owns_many(lambda: User.id)",
    ],
    ids=["many-to-one", "owns-many"],
)
def test_value_col_with_a_relation_specifier_raises_usage_error(line):
    # when / then
    with pytest.raises(UsageError, match="a relation specifier") as raised:
        declare_value_with_relation(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Fielded", "user")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("line", "fragment"),
    [
        (
            "rel: Owned[list[Child | Note]] = owns_many(lambda: Child.holder_id)",
            r"takes exactly Owned\[list\[E\]\]",
        ),
        (
            "rel: Rel[list[Note, Note]] = one_to_many(lambda: Note.holder_id)",
            r"takes exactly Rel\[list\[E\]\]",
        ),
    ],
    ids=["owned", "one-to-many"],
)
def test_entity_collection_relation_shape_message_names_the_exact_form(line, fragment):
    # when / then
    with pytest.raises(UsageError, match=fragment):
        declare_holder(line)


@pytest.mark.parametrize(
    ("line", "fragment"),
    [
        ("rel: Rel[None] = many_to_one(via=lambda: Holder.user_id)", "but None is not"),
        ("rel: Owned[list[object]] = owns_many(lambda: Child.holder_id)", "but object is not"),
        ("rel: Rel[int] = many_to_one(via=lambda: Holder.later_id)", "but int is not"),
    ],
    ids=["none", "object", "int"],
)
def test_entity_relation_to_a_class_that_is_not_an_entity_message_names_it(line, fragment):
    # when / then
    with pytest.raises(UsageError, match=fragment):
        declare_holder(line)


@pytest.mark.parametrize(
    "line",
    [
        "rel: Rel[typing.Missing] = many_to_one(via=lambda: Holder.user_id)",
        "rel: Owned[list[typing.Missing]] = owns_many(lambda: Child.holder_id)",
    ],
    ids=["many-to-one", "owned"],
)
def test_entity_relation_to_a_missing_attribute_of_a_bound_module_raises_usage_error(line):
    """``models.User`` while ``models`` is bound but has no ``User`` yet (a partly loaded module):
    a ``UsageError`` naming the attribute, not a raw ``AttributeError``."""
    # when / then
    with pytest.raises(UsageError, match="`Missing` is not defined yet") as raised:
        declare_holder(line)
    assert (raised.value.entity.__name__, raised.value.field) == ("Holder", "rel")  # type: ignore[union-attr]
