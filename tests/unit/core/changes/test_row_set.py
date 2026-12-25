"""``Entity.where(...)``: a description of rows (#83, ADR-0011)."""

from typing import Any

import pytest

from platina import Entity, RowSet, UsageError
from platina.core.expr.nodes import And
from tests.market.models import Item, Order, OrderStatus
from tests.support.commits import key

PAID = Order.status == OrderStatus.PAID
MINE = Order.user_id.is_null()


def test_a_row_set_holds_its_entity_and_every_predicate():
    # when
    found = Order.where(PAID, MINE)
    # then
    assert (found.entity, found.where) == (Order, And((PAID.node, MINE.node)))


def test_row_sets_are_equal_when_they_describe_the_same_rows():
    # when / then
    assert Order.where(PAID, MINE) == Order.where(Order.status == OrderStatus.PAID, MINE)
    assert Order.where(PAID) != Order.where(MINE)
    assert len({Order.where(PAID), Order.where(PAID)}) == 1


@pytest.mark.parametrize(
    ("preds", "message"),
    [
        ([], r"Order\.where\(\.\.\.\) got no predicate"),
        ([PAID, 7], r"Order\.where\(\.\.\.\) takes predicates, not int"),
        ([Order.status], "takes predicates, not Column"),
        ([Item.order_id == key(1)], r"got a predicate over Item\.order_id"),
    ],
)
def test_what_names_no_rows_of_the_entity_is_refused(preds, message):
    # given
    where: Any = Order.where
    # when / then
    with pytest.raises(UsageError, match=message):
        where(*preds)


def test_the_base_of_entities_has_no_rows():
    # given
    base: Any = Entity.where
    # when / then
    with pytest.raises(UsageError, match="Entity is the base of entities"):
        base(PAID)


def test_a_row_set_has_no_truth_value_and_no_constructor():
    # given
    make: Any = RowSet
    # when / then
    with pytest.raises(UsageError, match="its rows are not loaded"):
        bool(Order.where(PAID))
    with pytest.raises(TypeError, match=r"Entity\.where"):
        make(None)
