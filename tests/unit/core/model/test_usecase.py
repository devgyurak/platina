"""``@usecase``: ``bind`` and the direct call (#94, #12; design 4.5, 4.12; ADR-0002)."""

import inspect
import re
from decimal import Decimal

import pytest

from platina import (
    INJECTED,
    Bound,
    StepResult,
    UsageError,
    Usecase,
    step,
    usecase,
)
from platina.core.changes.bound import bound_arguments, bound_usecase
from platina.core.snapshot.ids import active_source, is_fallback_id
from tests.support import changes
from tests.support.changes import Cart, Line, cart_with, shown
from tests.support.fields import Money
from tests.support.usecases import (
    NAME,
    NOT_FUNCTIONS,
    NOW,
    SUSPENDING,
    VARIADIC,
    Service,
    add_line,
    add_line_with_ids_of,
    add_two_lines,
    add_two_lines_with,
    edit_all,
    edit_default,
    fill,
    forgets_line,
    nested_function,
    new_cart,
    raises,
    returns,
    takes_self,
    untyped,
)

KEY = Cart.stub().id

# --------------------------------------------------------------------------- declaration


def test_a_use_case_keeps_the_functions_name_document_and_signature():
    # when
    parameters = list(inspect.signature(fill).parameters)
    # then
    assert (fill.__name__, fill.__doc__) == ("fill", "Fill a cart.")
    assert parameters == ["cart", "count", "note", "now"]
    assert repr(fill) == "<usecase fill>"


def test_usecase_with_empty_options_declares_a_use_case():
    # when
    declared = usecase()(fill.__platina_function__)
    # then
    assert isinstance(declared, Usecase)


@pytest.mark.parametrize("function", SUSPENDING, ids=lambda f: f.__name__)
def test_usecase_refuses_a_function_that_suspends(function):
    # when / then
    with pytest.raises(UsageError, match="is not a plain function"):
        usecase(function)


@pytest.mark.parametrize("thing", NOT_FUNCTIONS, ids=["int", "builtin", "class", "usecase"])
def test_usecase_refuses_what_is_not_a_function(thing):
    # when / then
    with pytest.raises(UsageError, match="@usecase decorates a function"):
        usecase(thing)


def test_step_refuses_a_use_case():
    # when / then
    with pytest.raises(UsageError, match="@step decorates a function, not Usecase"):
        step(untyped(fill))


@pytest.mark.parametrize("function", VARIADIC, ids=["args", "kwargs"])
def test_usecase_refuses_parameters_without_a_name(function):
    # when / then
    with pytest.raises(UsageError, match=r"takes \*") as raised:
        usecase(function)
    assert "declare every parameter by name" in str(raised.value)


# --------------------------------------------------------------------------- bind


def test_bind_keeps_the_arguments_by_name_with_the_declared_defaults():
    # given
    cart = Cart.ref(KEY)
    # when
    bound = fill.bind(cart, note="x")
    # then
    assert isinstance(bound, Bound)
    assert bound_usecase(bound) == f"{NAME}.fill"
    assert list(bound_arguments(bound)) == ["cart", "count", "note"]
    assert bound_arguments(bound)["cart"] is cart
    assert (bound_arguments(bound)["count"], bound_arguments(bound)["note"]) == (2, "x")


def test_a_bound_shows_no_values():
    # when
    text = repr(fill.bind(Cart.ref(KEY), note="secret"))
    # then
    assert text == f"<{NAME}.fill.bind(cart, count, note)>"


def test_a_bound_keeps_its_arguments_when_the_mapping_it_was_built_from_changes():
    # given
    given = {"count": 1}
    bound = Bound("shop.pay", given)
    # when
    given["count"] = 2
    # then
    assert dict(bound_arguments(bound)) == {"count": 1}
    with pytest.raises(AttributeError, match="Bound is immutable"):
        untyped(bound).__platina_arguments__ = {}


def test_a_nested_use_case_has_the_qualified_name_in_its_bound():
    # given
    nested = usecase(nested_function())
    # when
    bound = nested.bind()
    # then
    assert bound_usecase(bound) == f"{NAME}.nested_function.<locals>.inner"


def test_bind_takes_a_parameter_named_self():
    # when
    bound = takes_self.bind(self=1)
    # then
    assert dict(bound_arguments(bound)) == {"self": 1}


@pytest.mark.parametrize("function", [Service.method, Service.static], ids=["method", "static"])
def test_usecase_refuses_a_function_of_a_class(function):
    # when
    with pytest.raises(UsageError, match="is a function of a class") as raised:
        usecase(function)
    # then
    assert "at module level" in str(raised.value)


def test_bind_refuses_the_marker_for_a_parameter_the_caller_gives():
    # when / then
    with pytest.raises(UsageError, match="got INJECTED for count, which the runner does not fill"):
        fill.bind(Cart.ref(KEY), count=INJECTED)


@pytest.mark.parametrize(
    "value",
    [
        [cart_with()],
        (1, cart_with()),
        {"a": [cart_with()]},
        {cart_with()},
        frozenset([cart_with()]),
    ],
    ids=["list", "tuple", "dict", "set", "frozenset"],
)
def test_bind_refuses_a_snapshot_in_a_collection(value):
    # when / then
    with pytest.raises(UsageError, match=r"bind\(more=...\) got a Cart that is not a ref"):
        edit_all.bind([Cart.ref(KEY)], value)


def test_bind_refuses_a_snapshot_that_is_a_declared_default():
    # when / then
    with pytest.raises(UsageError, match=r"bind\(cart=...\) got a Cart that is not a ref"):
        edit_default.bind()


def test_the_arguments_of_a_bound_cannot_be_changed():
    # given
    arguments = bound_arguments(fill.bind(Cart.ref(KEY)))
    # when / then
    with pytest.raises(TypeError):
        untyped(arguments)["count"] = 3


@pytest.mark.parametrize("value", [NOW, INJECTED], ids=["value", "marker"])
def test_bind_refuses_a_parameter_the_runner_fills(value):
    # when
    with pytest.raises(UsageError, match="got now, which the runner fills") as raised:
        fill.bind(Cart.ref(KEY), now=value)
    # then
    assert "leave now out" in str(raised.value)
    assert raised.value.usecase == f"{NAME}.fill"


@pytest.mark.parametrize(
    "cart",
    [cart_with(), changes.new_cart()],
    ids=["loaded", "new"],
)
def test_bind_refuses_a_snapshot(cart):
    # when
    with pytest.raises(UsageError, match="got a Cart that is not a ref") as raised:
        fill.bind(cart)
    # then
    assert "Cart.ref(id)" in str(raised.value)
    assert (raised.value.entity, raised.value.usecase) == (Cart, f"{NAME}.fill")


@pytest.mark.parametrize(
    ("args", "kwargs", "message"),
    [
        ((), {}, "missing a required argument: 'cart'"),
        ((), {"crat": 1}, "missing a required argument: 'cart'"),
        ((Cart.ref(KEY),), {"other": 1}, "unexpected keyword argument 'other'"),
        ((Cart.ref(KEY), 1, 2), {}, "too many positional arguments"),
    ],
)
def test_bind_checks_the_signature(args, kwargs, message):
    # when / then
    with pytest.raises(TypeError, match=re.escape("fill.bind(): ") + f".*{message}"):
        fill.bind(*args, **kwargs)


# --------------------------------------------------------------------------- direct call


def test_a_direct_call_gives_the_changes():
    # when
    result = fill(cart_with(), 3, now=NOW)
    # then
    assert isinstance(result, StepResult)
    assert shown(result) == ["update Cart count=3 note=2026-12-24T09:30:00+00:00"]


@pytest.mark.parametrize("kwargs", [{}, {"now": INJECTED}], ids=["left-out", "marker"])
def test_a_direct_call_needs_the_parameters_the_runner_fills(kwargs):
    # when
    with pytest.raises(UsageError, match="called directly without now") as raised:
        fill(cart_with(), **kwargs)
    # then
    assert "pass `now=...`" in str(raised.value)
    assert raised.value.usecase == f"{NAME}.fill"


def test_a_direct_call_checks_the_signature():
    # when / then
    with pytest.raises(TypeError, match=r"fill\(\): missing a required argument: 'cart'"):
        untyped(fill)(now=NOW)


def test_a_use_case_that_does_not_return_changes_is_refused():
    # when
    with pytest.raises(UsageError, match="not Changes") as raised:
        returns(None)
    # then
    assert raised.value.usecase == f"{NAME}.returns"


def test_an_entity_that_is_built_and_not_inserted_is_refused():
    # when
    with pytest.raises(UsageError, match="built a Line and did not insert it") as raised:
        forgets_line(cart_with())
    # then
    assert (raised.value.usecase, raised.value.entity) == (f"{NAME}.forgets_line", Line)


def test_an_exception_of_the_domain_passes_through_as_it_is():
    # given
    error = LookupError("no stock")
    # when
    with pytest.raises(LookupError) as raised:
        raises(error)
    # then
    assert raised.value is error


def test_a_use_case_runs_in_a_chain():
    # given
    ids = []
    # when
    result = add_two_lines(cart_with(), ids)
    # then
    assert shown(result) == ["update Cart", "  add Line count=1", "  add Line count=1"]


# --------------------------------------------------------------------------- IDs (#12)


def test_a_direct_call_uses_the_fallback_ids_and_removes_them():
    # given
    ids = []
    # when
    add_line(cart_with(), ids)
    # then
    assert is_fallback_id(ids[0])
    assert active_source() is None


def test_a_direct_call_keeps_an_active_source():
    # when
    ids = add_line_with_ids_of(KEY, cart_with())
    # then
    assert ids == [KEY]


def test_a_nested_call_draws_from_the_source_of_the_outer_call():
    # given
    keys = [Cart.stub().id, Cart.stub().id]
    # when
    ids = add_two_lines_with(iter(keys).__next__, cart_with())
    # then
    assert ids == keys


def test_a_stub_and_an_entity_the_call_builds_have_two_keys():
    # given
    ids = []
    before = Cart.stub()
    # when
    new_cart(ids, Money(amount=Decimal(1), currency="KRW"))
    after = Cart.stub()
    # then
    assert len({before.id, ids[0], after.id}) == 3
