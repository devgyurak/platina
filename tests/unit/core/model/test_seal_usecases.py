"""Seal's checks of use cases and the records it builds (#94; design 4.5, 8.2; ADR-0014)."""

from datetime import timedelta

import pytest

from platina import REPEATABLE_READ, Retry, SealError, SourceLocation, UsageError
from platina.core.model.registry import Registry, collect
from platina.core.plan.options import RunOptions
from tests.support.changes import Cart, Line, Tick, cart_with, shown
from tests.support.fields import Money
from tests.support.usecases import (
    ACT_LINE,
    NAME,
    NOW,
    USECASES,
    fill,
    filled_with,
    importing_module,
    seal_declarations,
    seal_module,
    untyped,
    usecase_module,
)

ACT = f"{USECASES}.act"

# --------------------------------------------------------------------------- registry


def test_collect_finds_the_use_cases_a_module_defines_once():
    # given
    module = usecase_module("order: Order", after="again = act\n")
    other = importing_module(module, "count: int")
    other.__dict__["imported"] = module.act
    # when
    registry = collect([module, other, module])
    # then
    assert registry.usecases == (module.act, other.act)


def test_collect_skips_a_use_case_built_in_a_function():
    # given
    after = (
        "def make():\n    @usecase\n    def inner() -> Changes: ...\n    return inner\n\n"
        "inner = make()\n"
    )
    module = usecase_module("order: Order", after=after)
    # when
    registry = collect([module])
    # then
    assert registry.usecases == (module.act,)
    assert Registry.of(module.inner).usecases == (module.inner,)


def test_a_registry_refuses_a_use_case_in_another_slot():
    # when / then
    with pytest.raises(UsageError, match="is not an entity class"):
        Registry(entities=untyped((fill,)))


def test_a_registry_refuses_a_class_as_a_use_case():
    # when / then
    with pytest.raises(UsageError, match="Cart is not a @usecase"):
        Registry(usecases=untyped((Cart,)))


def test_a_registry_refuses_a_use_case_twice():
    # when / then
    with pytest.raises(UsageError, match="lists one of its use cases twice"):
        Registry(usecases=(fill, fill))


# --------------------------------------------------------------------------- the record


def test_a_record_has_the_name_the_place_the_options_and_the_parameters():
    # given
    options = '(isolation=REPEATABLE_READ, retry=Retry(max_attempts=2), timeout="2s")'
    module = usecase_module("order: Order, count: int, *, now: Now = INJECTED", options=options)
    # when
    records = seal_module(module)
    # then
    record = records[ACT]
    assert list(records) == [ACT]
    assert record.name == ACT
    assert record.location == SourceLocation("shop/usecases.py", ACT_LINE, "act")
    assert record.options == RunOptions(
        REPEATABLE_READ, Retry(max_attempts=2), timedelta(seconds=2)
    )
    assert filled_with(record) == [("order", None), ("count", None), ("now", "now")]
    assert record.parameters[0].annotation is module.Order


def test_a_record_runs_the_function_on_a_value_for_every_parameter():
    # given
    record = seal_declarations(Cart, Line, Tick, Money, fill)[f"{NAME}.fill"]
    # when
    result = record.invoke({"now": NOW, "note": "n", "cart": cart_with(), "count": 7})
    # then
    assert shown(result) == ["update Cart count=7 note=n"]


def test_the_records_cannot_be_changed():
    # given
    records = seal_declarations(Cart, Line, Tick, Money, fill)
    # when / then
    with pytest.raises(TypeError):
        untyped(records)["x"] = records[f"{NAME}.fill"]


# --------------------------------------------------------------------------- INJECTED


@pytest.mark.parametrize("annotation", ["Now", "Clock", 'Annotated[Now, "x"]'])
def test_an_injected_type_is_found_through_aliases(annotation):
    # when
    records = seal_module(usecase_module(f"now: {annotation} = INJECTED"))
    # then
    assert filled_with(records[ACT]) == [("now", "now")]


@pytest.mark.parametrize("default", ["", " = None"], ids=["none", "another"])
def test_an_injected_type_without_the_marker_is_refused(default):
    # when
    with pytest.raises(SealError, match="act's parameter now is filled by the runner") as raised:
        seal_module(usecase_module(f"now: Now{default}"))
    # then
    assert "`now: Now = INJECTED`" in str(raised.value)
    assert raised.value.usecase == ACT
    assert "Location: shop/usecases.py:" in str(raised.value)


@pytest.mark.parametrize("annotation", ["Order", "datetime", "Now | None"])
def test_the_marker_on_another_parameter_is_refused(annotation):
    # when / then
    with pytest.raises(SealError, match="defaults to INJECTED, but the runner does not fill"):
        seal_module(usecase_module(f"x: {annotation} = INJECTED"))


@pytest.mark.parametrize("parameter", ["now: Now | None = None", "now: list[Now]", "x: Pair[Now]"])
def test_an_injected_type_inside_another_type_is_refused(parameter):
    # when
    with pytest.raises(SealError, match="has an injected type inside its annotation") as raised:
        seal_module(usecase_module(parameter))
    # then
    assert "same at every retry" in str(raised.value)


# --------------------------------------------------------------------------- annotations


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ("order", "parameter order has no annotation"),
        ("order: Missing", "an annotation cannot be evaluated: it raised NameError"),
        ('order: "Order"', "quotes a type inside its annotation"),
        ('order: Box["Order"]', "quotes a type inside its annotation"),
        ("order: Quoted[int]", "quotes a type inside its annotation"),
    ],
)
def test_an_annotation_that_says_nothing_is_refused(parameters, message):
    # when
    with pytest.raises(SealError, match=message) as raised:
        seal_module(usecase_module(parameters))
    # then
    assert raised.value.usecase == ACT


@pytest.mark.parametrize(
    ("parameters", "hint"),
    [
        ("order: Missing", f"define or import Missing in {USECASES}"),
        ("order: datetime.nope", "make the annotation evaluate"),
        ('order: "Order"', "remove the quotes or the `from __future__ import annotations`"),
    ],
)
def test_the_hint_says_what_to_change(parameters, hint):
    # when
    with pytest.raises(SealError) as raised:
        seal_module(usecase_module(parameters))
    # then
    assert str(raised.value.hint).startswith(hint)


@pytest.mark.parametrize(
    ("annotation", "after"),
    [
        ("Broken", "type Broken = list[Missing]\n"),
        ("Broken[int]", "type Broken[T] = list[Missing]\n"),
        ("Pair[Broken[int]]", "type Broken[T] = dict[T, Missing]\n"),
    ],
    ids=["plain", "generic", "as-an-argument"],
)
def test_an_alias_that_does_not_evaluate_is_refused(annotation, after):
    # when
    with pytest.raises(SealError, match="type alias Broken cannot be evaluated") as raised:
        seal_module(usecase_module(f"x: {annotation}", after=after))
    # then
    assert isinstance(raised.value.__cause__, NameError)


# --------------------------------------------------------------------------- outside the app


@pytest.mark.parametrize(
    ("annotation", "outside"),
    [
        ("Order", "Order"),
        ("Order | None", "Order"),
        ("list[Order]", "Order"),
        ("Id[Order]", "Order"),
        ("Tree", "Order"),
        ("Pair[int]", "Order"),
        ("Pair[Money]", "Order"),
        ("Callable[[Order], int]", "Order"),
        ("Money", "Money"),
        ("Paid", "Paid"),
    ],
)
def test_a_class_that_is_not_part_of_the_app_is_refused(annotation, outside):
    # given
    source = usecase_module("count: int")
    # when
    with pytest.raises(SealError, match=f"is a {outside}, which is not part of the app") as raised:
        seal_module(importing_module(source, f"x: {annotation}"))
    # then
    assert raised.value.entity is getattr(source, outside)
    assert f"list its module, '{USECASES}'" in str(raised.value)


def test_a_nested_class_is_refused_with_its_own_hint():
    # given
    after = 'class Outer:\n    class Row(Entity, table="r"):\n        id: Col[UUID] = pk()\n'
    module = usecase_module("x: Outer.Row", after="from uuid import UUID\n" + after)
    # when
    with pytest.raises(SealError, match=r"Outer\.Row, which is not part") as raised:
        seal_module(module)
    # then
    assert "at module level" in str(raised.value)


@pytest.mark.parametrize(
    "annotation", ["Orders", "Order | None", 'Literal["Order"]', "Id[Order]", "Tree", "Pair[int]"]
)
def test_a_use_case_naming_classes_of_the_app_seals(annotation):
    # when
    records = seal_module(usecase_module(f"x: {annotation}"))
    # then
    assert list(records) == [ACT]


def test_two_use_cases_of_one_name_are_refused():
    # given
    first, second = usecase_module("count: int"), usecase_module("count: int")
    # when
    with pytest.raises(SealError, match=f"two use cases are named {ACT}") as raised:
        seal_declarations(first.act, second.act)
    # then
    assert isinstance(raised.value.location, SourceLocation)
    assert raised.value.details[0][0] == "Also"
