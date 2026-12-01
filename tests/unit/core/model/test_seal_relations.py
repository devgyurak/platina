"""Seal's checks of relations (#9 part E2: R1-R5; #9 comment 7281900567, ADR-0010).

Each relation lambda is called and its result checked against the annotation; a violation is a
``SealError`` naming the declaring entity (``entity``) and the relation (``field``):
- R1: the annotated child class is the owner of the column ``target`` returns, and of the column
  ``order_by`` returns;
- R2: ``many_to_one(via=...)`` returns an ``fk`` or ``parent_fk`` column of the declaring class
  whose referenced entity is the annotated one (not another class's column, the pk or a plain
  column);
- R3: ``Rel[E | None]`` exactly when the key is nullable, both ways, over ``Id[...]`` and over an
  ``int`` key of an identity-keyed target;
- R4: a ``one_to_many`` target is an ``fk`` referencing the declaring class; an ``owns_many``
  target a ``parent_fk`` referencing it (a plain ``fk`` there is O1, ``test_seal_ownership``);
- R5: ``order_by`` returning a whole embedded value; ``one_to_many`` over a ``parent_fk``, whose
  hint names ``owns_many``. An ``order_by`` path (``Item.price.path(Money.amount)``) is recorded
  as the field and its part (``("price", "amount")``).
``many_to_one(via=...)`` over a ``parent_fk`` is allowed.

Class creation checks a relation annotation's exact shape on what it can see; a name defined after
the class hides it, so seal checks the shape again on the evaluated annotation
(``declare.relation_shape``): ``Rel[Later]`` with ``Later = list[User]`` is "takes exactly". The
annotated class must be an entity class: ``Entity`` itself or a plain class is "not an entity
class", never "list its module". The key a collection names is worded by its field kind
(``FIELD_KIND_NAMES``). An error about what a lambda returned carries that lambda's location.
"""

import pytest

from platina import SealError, SourceLocation
from platina.core.schema.entities import RelationInfo
from tests.support.seal import (
    VERSIONED,
    line_of,
    order_module,
    order_source,
    seal_modules,
    thing_module,
)

SHAPE_HIDDEN_BY_A_LATER_NAME = pytest.mark.parametrize(
    ("lines", "root", "after", "entity", "field"),
    [
        (
            (
                "user_id: Col[Id[User]] = fk(lambda: User)",
                "user: Rel[Later] = many_to_one(via=lambda: Thing.user_id)",
            ),
            (),
            "\n\nLater = list[User]\n",
            "Thing",
            "user",
        ),
        (
            ("root_id: Col[Id[Root]] = parent_fk(lambda: Root)",),
            ("things: Owned[list[Later]] = owns_many(lambda: Thing.root_id)",),
            "\n\nLater = Thing | None\n",
            "Root",
            "things",
        ),
        (
            (
                "user_id: Col[Id[User]] = fk(lambda: User)",
                "user: Rel[Later] = many_to_one(via=lambda: Thing.user_id)",
            ),
            (),
            "\n\ntype Later = User\n",
            "Thing",
            "user",
        ),
        (
            (
                "user_id: Col[Id[User]] = fk(lambda: User)",
                "user: Rel[Later] = many_to_one(via=lambda: Thing.user_id)",
            ),
            (),
            "\n\nLater = Annotated[User, 1]\n",
            "Thing",
            "user",
        ),
    ],
    ids=["many-to-one-list", "owns-many-optional", "type-alias", "annotated"],
)


@SHAPE_HIDDEN_BY_A_LATER_NAME
def test_seal_relation_whose_later_name_hides_a_wrong_shape_raises_seal_error(
    lines, root, after, entity, field
):
    # given
    module = thing_module(*lines, root=root, after=after)
    # when / then
    with pytest.raises(SealError, match="takes exactly") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.__dict__[entity], field)


@SHAPE_HIDDEN_BY_A_LATER_NAME
def test_seal_relation_whose_later_name_hides_a_wrong_shape_hint_names_the_shape(
    lines, root, after, entity, field
):
    # given
    module = thing_module(*lines, root=root, after=after)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert "where E names one entity class" in str(raised.value.hint)


@pytest.mark.parametrize(
    "later",
    ["\n\nLater = Entity\n", "\n\nclass Later:\n    pass\n"],
    ids=["entity-base", "plain-class"],
)
def test_seal_relation_to_a_later_name_that_is_no_entity_raises_seal_error(later):
    # given
    module = thing_module(
        "user_id: Col[Id[User]] = fk(lambda: User)",
        "user: Rel[Later] = many_to_one(via=lambda: Thing.user_id)",
        after=later,
    )
    # when / then
    with pytest.raises(SealError, match="not an entity class") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "user")


def test_seal_relation_to_the_entity_base_never_says_to_list_its_module():
    # given
    module = thing_module(
        "user_id: Col[Id[User]] = fk(lambda: User)",
        "user: Rel[Later] = many_to_one(via=lambda: Thing.user_id)",
        after="\n\nLater = Entity\n",
    )
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert "App(modules=" not in str(raised.value.hint)


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("payments: Rel[list[Item]] = one_to_many(lambda: Payment.order_id)", "payments"),
        (
            "payments: Rel[list[Payment]] = one_to_many(lambda: Payment.order_id, "
            "order_by=lambda: Item.position)",
            "payments",
        ),
        (
            "more: Owned[list[Item]] = owns_many(lambda: Item.order_id, "
            "order_by=lambda: Payment.position)",
            "more",
        ),
    ],
    ids=["target-of-another-class", "order-by-of-another-class", "owned-order-by-of-another-class"],
)
def test_seal_relation_column_not_of_the_annotated_child_raises_seal_error(line, name):
    # given
    module = order_module(line)
    # when / then
    with pytest.raises(SealError, match=rf"Order\.{name}") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Order, name)


@pytest.mark.parametrize(
    "line",
    [
        "x: Rel[User] = many_to_one(via=lambda: Payment.user_id)",
        "x: Rel[Order] = many_to_one(via=lambda: Order.id)",
        "x: Rel[User] = many_to_one(via=lambda: Order.number)",
        "x: Rel[Root] = many_to_one(via=lambda: Order.user_id)",
        "x: Rel[User] = many_to_one(via=lambda: User)",
    ],
    ids=["column-of-another-class", "primary-key", "plain-column", "other-entity", "not-a-column"],
)
def test_seal_many_to_one_via_that_is_not_a_key_to_the_annotated_entity_raises_seal_error(line):
    # given
    module = order_module(line)
    # when / then
    with pytest.raises(SealError, match=r"Order\.x") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Order, "x")


@pytest.mark.parametrize(
    "line",
    [
        "x: Rel[User | None] = many_to_one(via=lambda: Order.user_id)",
        "x: Rel[User] = many_to_one(via=lambda: Order.maybe_user_id)",
        "x: Rel[Counter | None] = many_to_one(via=lambda: Order.counter_id)",
        "x: Rel[Counter] = many_to_one(via=lambda: Order.maybe_counter_id)",
    ],
    ids=[
        "optional-over-non-null-id",
        "required-over-nullable-id",
        "optional-over-non-null-int",
        "required-over-nullable-int",
    ],
)
def test_seal_many_to_one_nullability_unlike_its_key_raises_seal_error(line):
    # given
    module = order_module(line)
    # when / then
    with pytest.raises(SealError, match=r"Order\.x") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Order, "x")


@pytest.mark.parametrize(
    ("line", "target", "key", "nullable"),
    [
        ("x: Rel[User] = many_to_one(via=lambda: Order.user_id)", "User", "user_id", False),
        (
            "x: Rel[User | None] = many_to_one(via=lambda: Order.maybe_user_id)",
            "User",
            "maybe_user_id",
            True,
        ),
        (
            "x: Rel[Counter] = many_to_one(via=lambda: Order.counter_id)",
            "Counter",
            "counter_id",
            False,
        ),
        (
            "x: Rel[Counter | None] = many_to_one(via=lambda: Order.maybe_counter_id)",
            "Counter",
            "maybe_counter_id",
            True,
        ),
    ],
    ids=["id", "nullable-id", "int", "nullable-int"],
)
def test_seal_many_to_one_matching_its_key_seals(line, target, key, nullable):
    # given
    module = order_module(line)
    # when
    relation = seal_modules(module).entity(module.Order).relations[1]
    # then
    assert (relation.name, relation.target, relation.key, relation.nullable) == (
        "x",
        module.__dict__[target],
        (key,),
        nullable,
    )


@pytest.mark.parametrize(
    "line",
    [
        "x: Rel[list[Payment]] = one_to_many(lambda: Payment.position)",
        "x: Rel[list[Payment]] = one_to_many(lambda: Payment.id)",
        "x: Rel[list[Payment]] = one_to_many(lambda: Payment.user_id)",
        "x: Owned[list[Item]] = owns_many(lambda: Item.position)",
        "x: Owned[list[Line]] = owns_many(lambda: Line.cart_id)",
    ],
    ids=[
        "one-to-many-plain-column",
        "one-to-many-primary-key",
        "one-to-many-fk-to-another-class",
        "owns-many-plain-column",
        "owns-many-parent-fk-of-another-class",
    ],
)
def test_seal_collection_target_that_is_not_a_key_to_the_declaring_class_raises_seal_error(line):
    # given
    module = order_module(line)
    # when / then
    with pytest.raises(SealError, match=r"Order\.x") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Order, "x")


def test_seal_one_to_many_order_by_a_whole_embedded_value_raises_seal_error():
    # given
    module = order_module(
        "x: Rel[list[Payment]] = one_to_many(lambda: Payment.order_id, "
        "order_by=lambda: Payment.amount)"
    )
    # when / then
    with pytest.raises(SealError, match=r"Order\.x") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Order, "x")


def test_seal_owns_many_order_by_a_path_records_the_field_and_its_part():
    # given
    module = thing_module(
        "root_id: Col[Id[Root]] = parent_fk(lambda: Root)",
        'price: Col[Money] = embedded(prefix="price_")',
        root=[
            "things: Owned[list[Thing]] = owns_many(lambda: Thing.root_id, "
            "order_by=lambda: Thing.price.path(Money.amount))"
        ],
    )
    # when
    relation = seal_modules(module).entity(module.Root).relation("things")
    # then
    assert relation.order_by == ("price", "amount")


def test_seal_one_to_many_over_a_parent_fk_raises_seal_error():
    # given
    module = order_module("x: Rel[list[Item]] = one_to_many(lambda: Item.order_id)")
    # when / then
    with pytest.raises(SealError, match=r"Order\.x") as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Order, "x")


def test_seal_one_to_many_over_a_version_column_names_the_version_column():
    # given
    module = thing_module(
        "x: Rel[list[Versioned]] = one_to_many(lambda: Versioned.v)", after=VERSIONED
    )
    # when / then
    with pytest.raises(
        SealError, match=r"names Versioned\.v, the version column, not a fk"
    ) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "x")


@pytest.mark.parametrize(
    ("line", "fragment"),
    [
        (
            "x: Rel[list[Payment]] = one_to_many(lambda: Payment.amount)",
            "Payment.amount, a whole embedded value, not a fk",
        ),
        ("x: Rel[list[Payment]] = one_to_many(lambda: Payment.id)", "Payment.id, the primary key"),
        (
            "x: Rel[list[Payment]] = one_to_many(lambda: Payment.position)",
            "Payment.position, a column, not a fk",
        ),
        (
            "x: Rel[list[Item]] = one_to_many(lambda: Item.order_id)",
            "Item.order_id, the parent key of an owned child",
        ),
    ],
    ids=["embedded", "primary-key", "plain-column", "parent-fk"],
)
def test_seal_one_to_many_over_a_column_that_is_no_fk_names_its_field_kind(line, fragment):
    # given
    module = order_module(line)
    # when / then
    with pytest.raises(SealError, match=fragment) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Order, "x")


@pytest.mark.parametrize(
    ("line", "needle"),
    [
        (
            "payments: Rel[list[Item]] = one_to_many(lambda: Payment.order_id)",
            "Payment.order_id)",
        ),
        (
            "payments: Rel[list[Payment]] = one_to_many(lambda: Payment.order_id, "
            "order_by=lambda: Item.position)",
            "Payment.order_id, order_by=lambda: Item.position",
        ),
        (
            "payments: Rel[list[Payment]] = one_to_many(lambda: Payment.position)",
            "Payment.position",
        ),
        ("user: Rel[Root] = many_to_one(via=lambda: Order.user_id)", "Order.user_id)"),
    ],
    ids=["owner-mismatch", "order-by-of-another-class", "not-an-fk", "many-to-one-other-entity"],
)
def test_seal_relation_lambda_returning_the_wrong_column_points_at_the_lambda(line, needle):
    # given
    source = order_source(line)
    module = order_module(line)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.location == SourceLocation(
        file="<string>", line=line_of(source, needle), function="Order.<lambda>"
    )


def test_seal_one_to_many_over_a_parent_fk_hint_names_owns_many():
    # given
    module = order_module("x: Rel[list[Item]] = one_to_many(lambda: Item.order_id)")
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert "owns_many" in str(raised.value.hint)


def test_seal_one_to_many_over_an_fk_to_the_declaring_class_seals():
    # given
    module = order_module(
        "x: Rel[list[Payment]] = one_to_many(lambda: Payment.order_id, "
        "order_by=lambda: Payment.position)"
    )
    # when
    relation = seal_modules(module).entity(module.Order).relation("x")
    # then
    assert relation == RelationInfo(
        name="x",
        kind="one_to_many",
        target=module.Payment,
        key=("order_id",),
        nullable=False,
        order_by=("position",),
    )


def test_seal_owns_many_over_a_plain_fk_hint_says_to_declare_a_parent_fk():
    # given
    module = order_module("x: Owned[list[Payment]] = owns_many(lambda: Payment.order_id)")
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.hint == (
        "an owned child points to its root with parent_fk(...): declare "
        "`order_id: Col[...] = parent_fk(lambda: Order)`"
    )


def test_seal_many_to_one_over_a_parent_fk_seals():
    # given: Item.order: Rel[Order] = many_to_one(via=lambda: Item.order_id)
    module = order_module()
    # when
    relations = seal_modules(module).entity(module.Item).relations
    # then
    assert (relations[0].kind, relations[0].target, relations[0].key) == (
        "many_to_one",
        module.Order,
        ("order_id",),
    )


def test_seal_reports_the_first_relation_in_declaration_order():
    # given
    module = order_module(
        "a: Rel[User] = many_to_one(via=lambda: Order.number)",
        "b: Rel[list[Payment]] = one_to_many(lambda: Payment.position)",
    )
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert raised.value.field == "a"
