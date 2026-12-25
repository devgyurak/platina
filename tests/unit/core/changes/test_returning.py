"""``Changes.returning``: a value for whoever runs the use case (design 4.5)."""

import pytest

from platina import Changes, ConflictingWrites, chain, step
from platina.core.changes.changes import record_of
from platina.core.changes.record import Returned
from tests.support.changes import Cart, cart_with, plus, shown


@step
def counted(cart: Cart, by: int) -> Changes:
    return cart.set(Cart.count.add(by)).returning(cart.count + by)


@step
def counted_twice(cart: Cart) -> Changes:
    with chain(cart) as (c, cart):
        first = c.run(counted, cart, 1)
        second = c.run(counted, cart, 1)
    return c.changes.returning((first, second, cart.count))


def test_a_step_gives_its_value_beside_its_changes():
    # when
    result = counted(cart_with(count=5), 2)
    # then
    assert result.value == 7
    assert counted_twice(cart_with(count=5)).value == (6, 7, 7)


def test_changes_that_return_a_value_keep_their_writes_wherever_it_is_said():
    # given
    cart = cart_with(count=5)
    # when
    before = Changes().returning(7) + cart.set(Cart.count.to(1))
    after = cart.set(Cart.count.to(1)) + Changes().returning(7)
    # then
    assert shown(before) == shown(after) == ["update Cart count=1"]
    assert (record_of(before).value, record_of(after).value) == (Returned(7), Returned(7))


def test_a_step_returns_one_value():
    # when / then
    with pytest.raises(ConflictingWrites, match="returns two values"):
        Changes().returning(None).returning(1)
    with pytest.raises(ConflictingWrites, match="returns two values"):
        plus(Changes().returning(1), Changes().returning(1))


def test_the_value_of_a_step_in_a_chain_is_not_the_chains():
    # given
    @step
    def silent(cart: Cart) -> Changes:
        with chain(cart) as (c, cart):
            c.run(counted, cart, 1)
        return c.changes

    # when / then
    assert silent(cart_with(count=5)).value is None
