"""The registry: an explicit, immutable object of the declarations an app consists of (#9 part
E2, ADR-0014).

``Registry.of(*classes)`` sorts each class by kind - an ``Entity`` subclass, a ``@value``, an
``@event`` - keeping the first position of a class given twice; anything else (``int``, a plain
class, an enum, ``Entity`` itself) is a ``UsageError`` naming it. Nested and function-local
classes are accepted there: only ``Registry.of`` can include them. The constructor itself checks
each slot: a class of another kind (or not a declaration) in a slot, and a class listed twice in
one, are ``UsageError``s.

``collect(modules)`` keeps, module by module and in namespace order, the declaration classes a
module defines: ``__module__`` is the module's name and ``__qualname__`` has no ``.``. It skips
re-exported classes (a class belongs to the module that defines it), objects that are not
classes, ``Entity``, plain classes and enums, nested and function-local classes; a class bound
under two names and a module given twice are collected once. Registries built from separate
fresh modules share nothing (each unit test runs on 8 threads).
"""

import pytest

from platina import Entity, Repository, UsageError
from platina.core.model.registry import Registry, collect
from tests.support.fields import rejects_new_attribute
from tests.support.loads import shop
from tests.support.seal import (
    CATALOG,
    importer_module,
    kinds_module,
    nested_module,
    registry_of_names,
    shop_module,
)

# --------------------------------------------------------------------------- Registry.of


def test_registry_of_sorts_classes_by_kind_in_argument_order():
    # given
    module = kinds_module()
    # when
    registry = Registry.of(module.Paid, module.Price, module.Order, module.Money, module.User)
    # then
    assert registry == Registry(
        entities=(module.Order, module.User),
        values=(module.Price, module.Money),
        events=(module.Paid,),
    )


def test_registry_of_keeps_a_class_given_twice_once_at_its_first_position():
    # given
    module = kinds_module()
    # when
    registry = Registry.of(module.User, module.Order, module.User)
    # then
    assert registry.entities == (module.User, module.Order)


@pytest.mark.parametrize(
    ("name", "fragment"),
    [("Helper", "Helper"), ("Status", "Status")],
    ids=["plain-class", "enum"],
)
def test_registry_of_a_module_class_that_is_not_a_declaration_raises_usage_error_naming_it(
    name, fragment
):
    # given
    module = kinds_module()
    # when / then
    with pytest.raises(UsageError, match=fragment):
        Registry.of(module.User, module.__dict__[name])


@pytest.mark.parametrize(
    ("cls", "fragment"), [(int, "int"), (Entity, "Entity")], ids=["int", "entity-base"]
)
def test_registry_of_a_class_that_is_not_a_declaration_raises_usage_error_naming_it(cls, fragment):
    # when / then
    with pytest.raises(UsageError, match=fragment):
        Registry.of(cls)


def test_registry_of_accepts_nested_and_function_local_classes():
    # given
    module = nested_module()
    # when
    registry = Registry.of(module.Outer.User, module.LocalUser)
    # then
    assert registry.entities == (module.Outer.User, module.LocalUser)


@pytest.mark.parametrize(
    ("slots", "fragment"),
    [
        ({"values": ("User",)}, "User is not a @value class"),
        ({"events": ("User",)}, "User is not an @event class"),
        ({"entities": ("Money",)}, "Money is not an entity class"),
        ({"values": ("Paid",)}, "Paid is not a @value class"),
        ({"events": ("Money",)}, "Money is not an @event class"),
    ],
    ids=[
        "entity-in-values",
        "entity-in-events",
        "value-in-entities",
        "event-in-values",
        "value-in-events",
    ],
)
def test_registry_constructor_with_a_class_in_the_wrong_slot_raises_usage_error(slots, fragment):
    # given
    module = kinds_module()
    # when / then
    with pytest.raises(UsageError, match=fragment):
        registry_of_names(module, **slots)


def test_registry_constructor_with_a_class_that_is_no_declaration_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match="int is not an entity class"):
        Registry(entities=(int,))


@pytest.mark.parametrize(
    ("slots", "kind"),
    [
        ({"entities": ("User", "Order", "User")}, "entity"),
        ({"values": ("Money", "Money")}, "value"),
        ({"events": ("Paid", "Paid")}, "event"),
    ],
    ids=["entities", "values", "events"],
)
def test_registry_constructor_listing_a_class_twice_raises_usage_error(slots, kind):
    # given
    module = kinds_module()
    # when / then
    with pytest.raises(UsageError, match=f"lists one of its {kind} classes twice"):
        registry_of_names(module, **slots)


def test_registry_constructor_with_each_class_in_its_slot_builds_the_registry():
    # given
    module = kinds_module()
    # when
    registry = Registry(entities=(module.User,), values=(module.Money,), events=(module.Paid,))
    # then
    assert registry == Registry.of(module.Paid, module.Money, module.User)


def test_registry_is_immutable():
    # given
    registry = Registry.of(kinds_module().User)
    # when
    rejected = rejects_new_attribute(registry, "entities")
    # then
    assert rejected


# --------------------------------------------------------------------------- collect


def test_collect_keeps_each_kind_in_definition_order():
    # given
    module = kinds_module()
    # when
    registry = collect([module])
    # then
    assert registry == Registry(
        entities=(module.User, module.Order),
        values=(module.Money, module.Price),
        events=(module.Paid,),
    )


def test_collect_skips_plain_classes_enums_and_objects_that_are_not_classes():
    # given: Helper, Status, Alias = User, constant = 7, function = lambda: User
    module = kinds_module()
    # when
    registry = collect([module])
    # then
    assert (*registry.entities, *registry.values, *registry.events) == (
        module.User,
        module.Order,
        module.Money,
        module.Price,
        module.Paid,
    )


def test_collect_never_collects_the_entity_base_bound_in_a_module():
    # given: every built module imports Entity
    module = kinds_module()
    # when
    registry = collect([module])
    # then
    assert Entity not in registry.entities


def test_collect_skips_a_class_another_module_defines():
    # given
    catalog = kinds_module(name=CATALOG)
    importer = importer_module(catalog, "shop.models")
    # when
    registry = collect([importer])
    # then
    assert registry.entities == (importer.Shop,)


def test_collect_attributes_a_re_exported_class_to_the_module_that_defines_it():
    # given
    catalog = kinds_module(name=CATALOG)
    importer = importer_module(catalog, "shop.models")
    # when
    registry = collect([importer, catalog])
    # then
    assert registry.entities == (importer.Shop, catalog.User, catalog.Order)


def test_collect_skips_nested_and_function_local_classes():
    # given: Outer.User, and LocalUser = make_user() (make_user.<locals>.User)
    module = nested_module()
    # when
    registry = collect([module])
    # then
    assert registry.entities == (module.Thing,)


def test_collect_keeps_a_module_given_twice_once():
    # given
    module = kinds_module()
    # when
    registry = collect([module, module])
    # then
    assert registry == collect([module])


def test_collect_takes_any_iterable_of_modules():
    # given
    module = kinds_module()
    # when
    registry = collect(iter([module]))
    # then
    assert registry == collect([module])


def test_collect_of_no_modules_is_an_empty_registry():
    # when
    registry = collect([])
    # then
    assert registry == Registry(entities=(), values=(), events=())


def test_collect_from_two_fresh_modules_of_one_source_shares_no_class():
    # given
    first = shop_module()
    second = shop_module()
    # when
    registries = (collect([first]), collect([second]))
    # then
    assert set(registries[0].entities).isdisjoint(registries[1].entities)


# --------------------------------------------------------------------------- repositories


def test_collect_finds_the_repository_classes_a_module_defines_and_no_instance():
    # given
    module = shop("order: Order")
    # when
    registry = collect([module])
    # then
    assert registry.repositories == (module.Orders,)


def test_registry_of_refuses_repository_itself():
    # when / then
    with pytest.raises(UsageError, match="Repository is not a declaration"):
        Registry.of(Repository)
