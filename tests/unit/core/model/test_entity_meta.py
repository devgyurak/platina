"""An entity's ``Meta`` and its ``@invariant`` methods at class creation; ``@value`` / ``@event``
classes refuse both (#9 part E3, maintainer 2026-12-01).

An entity may have a nested ``class Meta:`` whose attributes - dunder names ignored - are only
``indexes`` and ``checks``, each a tuple: ``indexes`` of ``Index`` instances, ``checks`` of
``Check`` instances. A ``UsageError`` naming the entity, with a hint, when the class is created
for an unknown attribute, a value that is not a tuple, a wrong element, an ``Index`` / ``Check``
holding something not callable (``Index(42)``: "not a lambda"), a ``Meta`` that is not a class
(``None`` included) and a ``Meta`` with a base class ("takes no base class": what it would inherit
is not read). A ``staticmethod``, ``classmethod``, ``property`` or ``cached_property`` wrapping an
``@invariant`` function is a ``UsageError`` at class creation naming the entity and the method
(``field=``) (``@invariant`` above them is one at decoration, ``test_constraints.py``). A
``@value`` or ``@event`` class with a ``Meta`` class or an ``@invariant`` method - plain or
wrapped in one of those four - is a ``UsageError`` when it is decorated, naming the class, and
the method for an invariant. What the lambdas return is seal's (``test_seal_constraints.py``).
"""

import pytest

from platina import UsageError
from tests.support.constraints import (
    DERIVED_META,
    META_BASE,
    checks,
    design_shop_module,
    indexes,
    invariant_method,
    mentions,
    meta,
    record_module,
    thing_module,
)

ACCEPTED_META = pytest.mark.parametrize(
    "block",
    [
        meta(),
        meta("indexes = ()"),
        meta("checks = ()"),
        meta(indexes("(Thing.a,)"), checks("Thing.a >= 0")),
        meta(checks("Thing.a >= 0"), indexes("(Thing.a,)")),
        meta('"""Table options."""', indexes("(Thing.a,)")),
        meta("__custom__ = 1", checks("Thing.a >= 0")),
    ],
    ids=[
        "empty",
        "no-indexes",
        "no-checks",
        "both",
        "checks-first",
        "docstring",
        "dunder-name",
    ],
)


@ACCEPTED_META
def test_entity_with_a_meta_of_indexes_and_checks_is_created(block):
    # when
    module = thing_module(block)
    # then
    assert module.Thing.__name__ == "Thing"


def test_design_example_with_meta_and_invariant_is_created():
    # when
    shop = design_shop_module()
    # then
    assert shop.Order.__name__ == "Order"


def test_entity_with_an_invariant_method_keeps_the_method():
    # when
    module = thing_module(invariant_method("a_known", "(Thing.a,)"))
    # then
    assert module.Thing.__dict__["a_known"](None) is True


REJECTED_META = pytest.mark.parametrize(
    "block",
    [
        meta("indexs = ()"),
        meta("indexes = ()", "ordering = ()"),
        meta("indexes = [Index(lambda: (Thing.a,))]"),
        meta("indexes = Index(lambda: (Thing.a,))"),
        meta("checks = [Check(lambda: Thing.a >= 0)]"),
        meta("checks = Check(lambda: Thing.a >= 0)"),
        meta("indexes = (Check(lambda: Thing.a >= 0),)"),
        meta("checks = (Index(lambda: (Thing.a,)),)"),
        meta("indexes = (lambda: (Thing.a,),)"),
        meta("checks = (lambda: Thing.a >= 0,)"),
        meta("indexes = (Index(42),)"),
        meta("checks = (Check(42),)"),
        "Meta = 1",
        "Meta = None",
        "Meta = (Index(lambda: (Thing.a,)),)",
    ],
    ids=[
        "unknown-attribute",
        "unknown-beside-known",
        "indexes-list",
        "indexes-single-index",
        "checks-list",
        "checks-single-check",
        "check-in-indexes",
        "index-in-checks",
        "lambda-in-indexes",
        "lambda-in-checks",
        "index-of-an-int",
        "check-of-an-int",
        "meta-not-a-class",
        "meta-none",
        "meta-a-tuple",
    ],
)


@REJECTED_META
def test_entity_with_a_malformed_meta_raises_usage_error(block):
    # when / then
    with pytest.raises(UsageError):
        thing_module(block)


@REJECTED_META
def test_entity_with_a_malformed_meta_names_the_entity(block):
    # when / then
    with pytest.raises(UsageError) as raised:
        thing_module(block)
    assert getattr(raised.value.entity, "__name__", None) == "Thing"


@REJECTED_META
def test_entity_with_a_malformed_meta_has_a_hint(block):
    # when / then
    with pytest.raises(UsageError) as raised:
        thing_module(block)
    assert raised.value.hint


@pytest.mark.parametrize("block", ["Meta = 1", "Meta = None"], ids=["int", "none"])
def test_entity_with_a_meta_that_is_not_a_class_says_so(block):
    # when / then
    with pytest.raises(UsageError, match="not a class"):
        thing_module(block)


@pytest.mark.parametrize(
    "block",
    [meta("indexes = (Index(42),)"), meta("checks = (Check(42),)")],
    ids=["index", "check"],
)
def test_entity_with_a_meta_item_holding_an_int_says_not_a_lambda(block):
    # when / then
    with pytest.raises(UsageError, match="not a lambda"):
        thing_module(block)


def test_entity_with_a_meta_deriving_from_a_base_class_raises_usage_error():
    # when / then
    with pytest.raises(UsageError, match="takes no base class"):
        thing_module(DERIVED_META, before=META_BASE)


def test_entity_with_a_meta_deriving_from_a_base_class_names_the_entity():
    # when / then
    with pytest.raises(UsageError) as raised:
        thing_module(DERIVED_META, before=META_BASE)
    assert getattr(raised.value.entity, "__name__", None) == "Thing"


DESCRIPTOR_WRAPPERS = pytest.mark.parametrize(
    "wrapper", ["staticmethod", "classmethod", "property", "cached_property"]
)


@DESCRIPTOR_WRAPPERS
def test_entity_with_a_descriptor_wrapping_an_invariant_raises_usage_error(wrapper):
    # when / then
    with pytest.raises(UsageError):
        thing_module(invariant_method("a_known", "(Thing.a,)", wrapper=wrapper))


@DESCRIPTOR_WRAPPERS
def test_entity_with_a_descriptor_wrapping_an_invariant_names_the_entity_and_method(wrapper):
    # when / then
    with pytest.raises(UsageError) as raised:
        thing_module(invariant_method("a_known", "(Thing.a,)", wrapper=wrapper))
    assert (getattr(raised.value.entity, "__name__", None), raised.value.field) == (
        "Thing",
        "a_known",
    )


@DESCRIPTOR_WRAPPERS
def test_entity_with_a_descriptor_wrapping_an_invariant_hints_at_removing_it(wrapper):
    # when / then
    with pytest.raises(UsageError) as raised:
        thing_module(invariant_method("a_known", "(Thing.a,)", wrapper=wrapper))
    assert mentions(str(raised.value.hint), f"remove @{wrapper}", "def a_known(self)")


RECORD_CONSTRAINTS = pytest.mark.parametrize(
    ("block", "field"),
    [
        (meta("checks = ()"), None),
        (meta(), None),
        (invariant_method("positive", "(Extra.amount,)"), "positive"),
        (invariant_method("positive", "(Extra.amount,)", wrapper="staticmethod"), "positive"),
        (invariant_method("positive", "(Extra.amount,)", wrapper="classmethod"), "positive"),
        (invariant_method("positive", "(Extra.amount,)", wrapper="property"), "positive"),
        (invariant_method("positive", "(Extra.amount,)", wrapper="cached_property"), "positive"),
    ],
    ids=[
        "meta",
        "empty-meta",
        "invariant",
        "invariant-in-staticmethod",
        "invariant-in-classmethod",
        "invariant-in-property",
        "invariant-in-cached-property",
    ],
)


@RECORD_CONSTRAINTS
@pytest.mark.parametrize("kind", ["value", "event"])
def test_value_or_event_with_a_meta_or_an_invariant_raises_usage_error(kind, block, field):
    # when / then
    with pytest.raises(UsageError):
        record_module(kind, block)


@RECORD_CONSTRAINTS
@pytest.mark.parametrize("kind", ["value", "event"])
def test_value_or_event_with_a_meta_or_an_invariant_names_the_class_and_method(kind, block, field):
    # when / then
    with pytest.raises(UsageError) as raised:
        record_module(kind, block)
    assert (getattr(raised.value.entity, "__name__", None), raised.value.field) == (
        "Extra",
        field,
    )


@RECORD_CONSTRAINTS
@pytest.mark.parametrize("kind", ["value", "event"])
def test_value_or_event_with_a_meta_or_an_invariant_names_the_decorator(kind, block, field):
    # when / then
    with pytest.raises(UsageError) as raised:
        record_module(kind, block)
    assert mentions(str(raised.value.args[0]), "Extra", f"@{kind}")
