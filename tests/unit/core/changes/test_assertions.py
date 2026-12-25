"""What a test asks a ``StepResult`` (#27, design 4.12), on the market of spike 0002."""

from decimal import Decimal
from typing import Any

import pytest

from platina import Changes, Id, UsageError, chain, insert, step
from platina.testing import Add
from tests.market.models import (
    Account,
    Address,
    Item,
    Leg,
    LegSide,
    Money,
    Order,
    OrderStatus,
    Transfer,
    User,
)
from tests.market.usecases import merge, transfer
from tests.support.kinds_rows import Member, Seat, Team
from tests.support.rows import each

WON = "KRW"


def won(amount):
    return Money(amount=Decimal(amount), currency=WON)


def item(variant, quantity=1, **keys):
    return Item.stub(variant=variant, quantity=quantity, price=won(5), position=0, **keys)


def order(*items):
    return Order.stub(status=OrderStatus.PENDING, total=won(0), items=list(items), user_id=None)


@step
def retotalled(order: Order, amount: int) -> Changes:
    return order.set(Order.total.to(won(amount)), Order.status.to(OrderStatus.PAID))


@step
def retotalled_twice(order: Order) -> Changes:
    with chain(order) as (c, order):
        c.run(retotalled, order, 1)
        c.run(retotalled, order, 2)
    return c.changes


@step
def swapped(order: Order, gone: Item, user: Id[User] | None) -> Changes:
    new = Item(variant="new", quantity=1, price=won(1), position=1)
    return order.set(Order.items.remove(gone), Order.items.add(new), Order.user_id.to(user))


# --------------------------------------------------------------------------- updated


def test_a_write_is_looked_up_by_row_and_column():
    # given
    src, dst = Account.stub(balance=won(10)), Account.stub(balance=won(0))
    # when
    r = transfer(src, dst, won(4))
    # then
    assert r.updated(src)[Account.balance.path(Money.amount)] == Add(Decimal(-4))
    assert r.updated(dst)[Account.balance.path(Money.amount)] == Add(Decimal(4))
    assert Account.balance in r.updated(src)
    assert Account.allow_overdraft not in r.updated(src)


def test_a_part_of_a_value_written_as_a_whole_is_read_from_it():
    # given
    row = order()
    # when
    r = retotalled(row, 7)
    # then
    assert r.updated(row)[Order.total] == won(7)
    assert r.updated(row)[Order.total.path(Money.amount)] == Decimal(7)


def test_every_write_of_a_row_is_compared_at_once():
    # given
    row = order()
    # when: the steps of a chain are one write
    r = retotalled_twice(row)
    # then
    assert r.updated(row).operations == [
        Order.total.to(won(2)),
        Order.status.to(OrderStatus.PAID),
    ]
    assert len(r.updated(row)) == 2


def test_a_child_is_looked_up_like_its_root():
    # given
    tea = item("tea", 1)
    src, dst = order(item("tea", 3)), order(tea)
    # when
    r = merge(src, dst, None)
    # then: the child the order holds, not the stub it was made of
    assert r.updated(dst.items[0])[Item.quantity] == Add(3)
    assert r.updated(tea)[Item.quantity] == Add(3)


def test_a_row_that_was_not_written_is_false():
    # given
    row = order()
    # when
    r = retotalled(row, 7)
    # then
    assert not r.updated(order())
    assert repr(r.updated(order())) == "nothing of Order"


def test_a_column_that_was_not_written_shows_what_was():
    # given
    row = order()
    r = retotalled(row, 7)
    # when
    with pytest.raises(UsageError, match=r"Order\.user_id was not written") as raised:
        r.updated(row)[Order.user_id]
    # then
    assert "Written: Order.total.to(" in str(raised.value)


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (lambda: Order.ref(Order.stub().id), "this Order is a ref"),
        (lambda: opened(order()).inserted(Order)[0], "this Order is a new row"),
        (lambda: 7, "not int"),
        (lambda: Order, "not type"),
    ],
)
def test_only_a_loaded_row_can_be_asked_about(row, message):
    # given
    r = retotalled(order(), 7)
    # when / then
    with pytest.raises(UsageError, match=message):
        r.updated(row())
    with pytest.raises(UsageError, match=message):
        r.removed(row())


def test_a_write_is_looked_up_by_a_column_only():
    # given
    row = order()
    by_name: Any = retotalled(row, 7).updated(row)
    # when / then
    with pytest.raises(UsageError, match="by column, not by str"):
        by_name["total"]


def test_a_column_of_another_entity_is_no_answer():
    # given
    row = order(item("tea"))
    written: Any = swapped(row, row.items[0], User.stub().id).updated(row)
    # when / then
    assert Order.user_id in written
    with pytest.raises(UsageError, match=r"Address\.user_id is not a column of Order"):
        written[Address.user_id]
    with pytest.raises(UsageError, match=r"Address\.user_id is not a column of Order"):
        _ = Address.user_id in written


# --------------------------------------------------------------------------- inserted, removed


@step
def dropped(order: Order, lone: Item) -> Changes:
    return order.delete()


@pytest.mark.parametrize("row", [order(item("tea")), Order.stub()])
def test_a_deleted_root_takes_a_child_that_was_loaded_apart(row):
    # given
    same, other = item("jam", order_id=row.id), item("jam", order_id=Order.stub().id)
    # when
    r = dropped(row, same)
    # then
    assert r.removed(same)
    assert not r.removed(other)
    assert not r.removed(Account.stub(balance=won(0)))
    assert not r.removed(Leg.stub(side=LegSide.DEBIT, amount=won(1)))


@step
def disbanded(team: Team) -> Changes:
    return team.delete()


def test_a_deleted_root_leaves_the_rows_that_it_does_not_own():
    # given
    team = Team.stub(members=[Member.stub()], seats=[Seat.stub(id=1)])
    # when
    r = disbanded(team)
    # then
    assert r.removed(team.seats[0])
    assert not r.removed(team.members[0])


def test_a_child_whose_root_is_not_known_has_no_answer():
    # given
    lone = item("tea")
    r = dropped(Order.stub(), lone)
    # when / then
    with pytest.raises(UsageError, match="its order_id is not known") as raised:
        r.removed(lone)
    assert "Item.stub(order_id=...)" in str(raised.value)


@step
def opened(root: Order) -> Changes:
    new = Item(variant="a", quantity=1, price=won(1), position=0)
    return insert(Order(status=OrderStatus.PENDING, total=won(0)), Order.items.add(new))


def test_the_rows_of_a_new_root_are_written_too():
    # when
    r = opened(order())
    # then
    assert each(r.written, "__class__") == [Order, Item]


def test_new_rows_are_found_by_class_with_the_key_of_their_root():
    # when
    r = transfer(Account.stub(balance=won(10)), Account.stub(balance=won(0)), won(4))
    # then
    (made,), legs = r.inserted(Transfer), r.inserted(Leg)
    assert each(legs, "transfer_id") == [made.id, made.id]
    assert each(legs, "amount") == [won(4), won(4)]
    assert r.inserted(Order) == []


def test_a_deleted_root_takes_its_loaded_children_with_it():
    # given
    src, dst = order(item("jam")), order(item("tea"))
    # when
    r = merge(src, dst, None)
    # then
    assert (r.removed(src), r.removed(src.items[0])) == (True, True)
    assert (r.removed(dst), r.removed(dst.items[0])) == (False, False)
    assert each(r.inserted(Item), "variant") == ["jam"]


def test_a_child_that_its_root_removes_is_removed():
    # given
    row = order(item("tea"), item("jam"))
    # when
    r = swapped(row, row.items[0], None)
    # then
    assert (r.removed(row.items[0]), r.removed(row.items[1])) == (True, False)


def test_the_written_rows_are_all_there_are():
    # given
    row = order(item("tea"))
    user = User.stub()
    # when
    r = swapped(row, row.items[0], user.id)
    # then
    assert r.written == [row, row.items[0], *r.inserted(Item)]


def test_a_step_that_changes_nothing_wrote_no_row():
    # given
    nothing = step(_nothing)
    # when / then
    assert nothing().written == []


def _nothing() -> Changes:
    return Changes()


def test_rows_inserted_side_by_side_keep_their_order():
    # given
    both = step(_two_accounts)
    # when / then
    assert each(both().inserted(Account), "balance") == [won(1), won(2)]


def _two_accounts() -> Changes:
    return insert(Account(balance=won(1))) + insert(Account(balance=won(2)))
