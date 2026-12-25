"""``contents`` and ``compiled`` (#27)."""

from typing import cast

import pytest

from platina import App, Id, UsageError
from platina.testing import compiled, contents
from tests.market.models import Item, Order, User
from tests.market.reading import order_queries
from tests.support.commits import key
from tests.venue.models import Booking, Coupon, Redemption
from tests.venue.usecases import redemptions_by


def test_a_row_with_its_loaded_relations_is_a_dict():
    # given
    user = User.stub(id=key(1), first_name="Ada")
    order = Order.stub(id=key(2), user=user, items=[Item.stub(id=key(3), quantity=1)])
    # when
    found = contents(order)
    # then: a column nobody gave is not there, nor is a relation that was not loaded
    assert found == {
        "id": key(2),
        "status": Order.stub().status,
        "user_id": key(1),
        "user": {"id": key(1), "first_name": "Ada", "default_address_id": None},
        "items": [{"id": key(3), "order_id": key(2), "quantity": 1}],
    }


def test_aggregates_differ_by_a_child_where_their_roots_are_equal():
    # given
    one = Order.stub(id=key(2), items=[Item.stub(id=key(3), quantity=1)])
    other = Order.stub(id=key(2), items=[Item.stub(id=key(3), quantity=2)])
    # when / then
    assert one == other
    assert contents(one) != contents(other)


def test_a_ref_has_no_contents():
    # when / then
    with pytest.raises(UsageError, match="this Order is a ref"):
        contents(Order.ref(key(1)))


def test_the_sql_of_a_row_set_needs_no_database():
    # given
    app = App(dsn="host=nowhere", modules=["tests.venue"])
    rows = redemptions_by(Booking.stub(customer_id=key(1)), Coupon.stub(id=key(2)))
    # when
    found = compiled(app, rows)
    # then
    assert found.sql.startswith("SELECT ")
    assert found.sql.endswith(
        'FROM "redemptions" AS t WHERE t."coupon_id" = %s::uuid AND t."customer_id" = %s::uuid '
        'ORDER BY t."id"'
    )
    assert found.params == (key(2), key(1))
    assert rows.entity is Redemption


def test_the_sql_of_a_query_is_what_a_run_sends():
    # given
    app = App(dsn="host=nowhere", modules=["tests.market"])
    # when
    found = compiled(app, order_queries.lines(cast("Id[Order]", key(1))))
    # then
    assert found.sql.startswith("SELECT ")
    assert key(1) in found.params
