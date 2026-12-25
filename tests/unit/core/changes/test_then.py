"""``then``: use cases to run after the commit (#32, design 4.10, ADR-0021)."""

import pytest

from platina import Bound, Changes, Id, UsageError, chain, step, then, usecase
from tests.bank.models import Layout, Payment, State
from tests.bank.usecases import confirm, refuse, write_receipt
from tests.support.changes import Cart, cart_with
from tests.support.commits import key
from tests.support.jobs import untyped

PAYMENT = untyped(key(1))
FIRST = refuse.bind(payment=Payment.ref(PAYMENT))
SECOND = confirm.bind(payment=Payment.ref(PAYMENT), approval="ok")


@step
def counted(cart: Cart, then_: object) -> Changes:
    return cart.set(Cart.count.add(1)) + then(untyped(then_))


@step
def followed_by(*bounds: Bound) -> Changes:
    return sum(map(then, bounds), Changes())


@step
def counted_twice(cart: Cart) -> Changes:
    with chain(cart) as (c, cart):
        c.run(counted, cart, FIRST)
        c.run(counted, cart, SECOND)
    return c.changes


def test_plus_keeps_the_use_cases_in_order():
    # when
    changes = then(FIRST) + then(SECOND) + then(FIRST)
    result = followed_by(FIRST, SECOND, FIRST)
    # then
    assert "3 use case(s) after it" in repr(changes)
    assert result.then == [FIRST, SECOND, FIRST]


def test_a_step_shows_what_follows_it():
    # when
    result = counted(cart_with(count=1), FIRST)
    # then
    assert result.then == [FIRST]


def test_a_chain_keeps_the_use_cases_of_its_steps():
    # when
    result = counted_twice(cart_with(count=1))
    # then
    assert result.then == [FIRST, SECOND]


@pytest.mark.parametrize("given_", [refuse, None, "refuse"])
def test_only_a_bound_use_case_follows(given_):
    # when / then
    with pytest.raises(UsageError, match=r"\.bind\("):
        then(untyped(given_))


# --------------------------------------------------------------------------- equality of bounds


def receipt(**changed: object):
    given_ = {"payment": Payment.ref(PAYMENT), "layout": Layout((), State.CONFIRMED)}
    return write_receipt.bind(**untyped(given_ | changed))


def test_bounds_are_equal_when_they_would_do_the_same():
    # when / then
    assert receipt() == receipt()
    assert hash(receipt()) == hash(receipt())


@pytest.mark.parametrize(
    "other",
    [
        receipt(payment=Payment.ref(untyped(key(2)))),
        receipt(payment=Payment.ref(PAYMENT, expected_version=3)),
        receipt(layout=Layout((), State.REFUSED)),
        receipt(copies=2),
        FIRST,
        "a receipt",
    ],
)
def test_bounds_differ_in_the_use_case_the_row_or_a_value(other):
    # when / then
    assert receipt() != other


@usecase
def of_ids(ids: list[Id[Payment]]) -> Changes: ...


def test_a_bound_with_a_list_has_a_hash():
    # when / then
    assert hash(of_ids.bind(ids=[PAYMENT])) == hash(of_ids.bind(ids=[PAYMENT]))
