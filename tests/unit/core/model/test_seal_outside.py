"""A class outside the registry is not part of the app (#9 part E2: F9; ADR-0014 point 6).

A declaration class that a sealed declaration reaches through its annotations or specifiers and
that is not in the registry is a ``SealError`` naming the class and its module, on the field
that reaches it: an ``fk`` / ``parent_fk`` target, the ``E`` of ``Id[E]``, a relation's
annotated entity, an ``embedded()`` value class, a value field's ``Id[X]``, an event field's
``Id[X]`` or ``@value`` type and an event's aggregate root. The hint depends on why the class is
outside:
- declared at module level in a module not given to ``collect``: list that module in
  ``App(modules=...)``;
- nested in another class or built in a function (a ``.`` or ``<locals>`` in its
  ``__qualname__``): never collected, even with its module listed, so declare it at module level
  - never "list the module". Only ``Registry.of`` can include such a class.
"""

import pytest

from platina import SealError
from tests.support.seal import (
    CATALOG,
    PAIR,
    catalog_module,
    nested_module,
    outside_module,
    seal_classes,
    seal_modules,
)

REACHING_LINES = pytest.mark.parametrize(
    ("lines", "after", "entity", "field", "outside"),
    [
        (("user_id: Col[Id[User]] = fk(lambda: User)",), "", "Thing", "user_id", "User"),
        (("other: Col[Id[User]]",), "", "Thing", "other", "User"),
        (("root_id: Col[Id[Root]] = parent_fk(lambda: Root)",), "", "Thing", "root_id", "Root"),
        (
            ("notes: Rel[list[Note]] = one_to_many(lambda: Note.thing_id)",),
            "",
            "Thing",
            "notes",
            "Note",
        ),
        (('total: Col[Money] = embedded(prefix="total_")',), "", "Thing", "total", "Money"),
        (
            (),
            "\n\n@event(aggregate=lambda: Shipped.home_id)\nclass Shipped:\n"
            "    home_id: Col[Id[Home]]\n    user_id: Col[Id[User]]\n",
            "Shipped",
            "user_id",
            "User",
        ),
        (
            (),
            "\n\n@event(aggregate=lambda: Shipped.home_id)\nclass Shipped:\n"
            "    home_id: Col[Id[Home]]\n    total: Col[Money]\n",
            "Shipped",
            "total",
            "Money",
        ),
        (
            (),
            "\n\n@event(aggregate=lambda: Shipped.root_id)\nclass Shipped:\n"
            "    root_id: Col[Id[Root]]\n",
            "Shipped",
            "root_id",
            "Root",
        ),
        ((), PAIR, "Pair", "user_id", "User"),
    ],
    ids=[
        "fk-target",
        "id-of-a-plain-column",
        "parent-fk-target",
        "relation-entity",
        "embedded-value",
        "event-id-field",
        "event-value-field",
        "event-aggregate-root",
        "value-id-field",
    ],
)


@REACHING_LINES
def test_seal_declaration_reaching_a_class_of_an_unlisted_module_raises_seal_error(
    lines, after, entity, field, outside
):
    # given: the class is defined in shop.catalog and re-exported by shop.models
    models = outside_module(catalog_module(), *lines, after=after)
    # when / then
    with pytest.raises(SealError, match=outside) as raised:
        seal_modules(models)
    assert (raised.value.entity, raised.value.field) == (models.__dict__[entity], field)


@REACHING_LINES
def test_seal_class_of_an_unlisted_module_message_names_its_module(
    lines, after, entity, field, outside
):
    # given
    models = outside_module(catalog_module(), *lines, after=after)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(models)
    assert CATALOG in str(raised.value.args[0])


@REACHING_LINES
def test_seal_class_of_an_unlisted_module_hint_says_to_list_its_module(
    lines, after, entity, field, outside
):
    # given
    models = outside_module(catalog_module(), *lines, after=after)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(models)
    assert "App(modules=" in str(raised.value.hint)


def test_seal_event_aggregate_root_of_an_unlisted_module_points_at_the_aggregate_lambda():
    # given
    after = (
        "\n\n@event(aggregate=lambda: Shipped.root_id)\nclass Shipped:\n"
        "    root_id: Col[Id[Root]]\n"
    )
    models = outside_module(catalog_module(), after=after)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(models)
    assert raised.value.location is not None
    assert raised.value.location.function == "<lambda>"


def test_seal_with_the_defining_module_listed_too_seals():
    # given
    catalog = catalog_module()
    models = outside_module(
        catalog,
        "user_id: Col[Id[User]] = fk(lambda: User)",
        "root_id: Col[Id[Root]] = parent_fk(lambda: Root)",
    )
    # when
    sealed = seal_modules(models, catalog)
    # then
    assert sealed.entity(models.Thing).root is catalog.Root


NESTED_LINES = pytest.mark.parametrize(
    ("line", "outside"),
    [
        ("user_id: Col[Id[Outer.User]] = fk(lambda: Outer.User)", "User"),
        ("user_id: Col[Id[LocalUser]] = fk(lambda: LocalUser)", "User"),
    ],
    ids=["nested", "function-local"],
)


@NESTED_LINES
def test_seal_declaration_reaching_a_nested_class_raises_seal_error(line, outside):
    # given
    module = nested_module(line)
    # when / then
    with pytest.raises(SealError, match=outside) as raised:
        seal_modules(module)
    assert (raised.value.entity, raised.value.field) == (module.Thing, "user_id")


@NESTED_LINES
def test_seal_nested_class_hint_says_to_declare_it_at_module_level(line, outside):
    # given
    module = nested_module(line)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert "at module level" in str(raised.value.hint)


@NESTED_LINES
def test_seal_nested_class_hint_never_says_to_list_the_module(line, outside):
    # given
    module = nested_module(line)
    # when / then
    with pytest.raises(SealError) as raised:
        seal_modules(module)
    assert "App(modules=" not in str(raised.value.hint)


def test_seal_of_a_registry_that_includes_the_nested_class_seals():
    # given
    module = nested_module("user_id: Col[Id[Outer.User]] = fk(lambda: Outer.User)")
    # when
    sealed = seal_classes(module.Outer.User, module.Thing)
    # then
    assert sealed.entity(module.Thing).columns[1].references is module.Outer.User
