"""The Hypothesis strategies for users' rows (#27)."""

from datetime import timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from hypothesis.errors import NoSuchExample

from platina import UsageError
from platina.core.model.checks import check_value
from platina.testing import contents
from platina.testing.strategies import operations, snapshots
from tests.market.models import Item, Order, User
from tests.support.kinds_rows import (
    Everything,
    Letter,
    Mark,
    Member,
    Person,
    Seat,
    Team,
    columns_of,
    contradictions,
    people,
    refused,
    simplest,
)
from tests.support.rows import each
from tests.venue.models import Hold, Ticket

NAMED = snapshots(Person, id=st.just(1))


@given(snapshots(Everything))
def test_every_column_has_a_value_its_type_takes(row):
    # when / then
    assert refused(row, check_value) == []


@given(snapshots(Order, items=st.lists(snapshots(Item, quantity=st.integers(1, 9)), max_size=3)))
def test_the_rows_of_a_relation_carry_the_key_of_their_root(order):
    # when
    found = contents(order)
    # then
    assert set(each(order.items, "order_id")) <= {order.id}
    assert set(each(order.items, "quantity")) <= set(range(1, 10))
    assert "user" not in found
    assert order.version >= 1


@given(snapshots(Team, members=st.lists(snapshots(Member), max_size=3)))
def test_a_row_that_may_point_nowhere_points_at_the_row_it_is_loaded_with(team):
    # when / then
    assert set(each(team.members, "team_id")) <= {team.id}


@pytest.mark.parametrize(("name", "child"), [("seats", Seat), ("members", Member)])
def test_the_rows_of_a_relation_have_keys_that_differ(name, child):
    # given
    several = st.lists(snapshots(child), min_size=3, max_size=3)

    # when / then
    @given(snapshots(Team, **{name: several}))
    def three_keys(team):
        assert len(set(each(getattr(team, name), "id"))) == 3

    three_keys()


def test_a_key_that_is_drawn_twice_becomes_the_next_free_one():
    # given
    seats = st.lists(snapshots(Seat), min_size=3, max_size=3)
    # when: the simplest example draws the key 1 for each
    team = simplest(snapshots(Team, seats=seats))
    # then
    assert each(team.seats, "id") == [1, 2, 3]
    assert each(team.seats, "team_id") == [team.id] * 3


def test_a_row_that_gets_another_key_takes_its_own_rows_along():
    # given
    seat = snapshots(Seat, marks=st.lists(snapshots(Mark), min_size=1, max_size=1))
    # when: the simplest example draws the key 1 for both seats
    team = simplest(snapshots(Team, seats=st.lists(seat, min_size=2, max_size=2)))
    # then
    (one,), (other,) = each(team.seats, "marks")
    assert each(team.seats, "id") == [1, 2]
    assert (one.seat_id, other.seat_id) == (1, 2)


@given(people())
def test_the_rows_of_one_draw_agree_with_each_other(person):
    # when / then
    assert contradictions(person) == []


def test_every_row_of_the_simplest_draw_has_the_next_free_key():
    # when
    person = simplest(people())
    # then: the related rows in the order of the class, each with its own
    assert contradictions(person) == []
    assert each([person, person.boss, *person.reports], "id") == [1, 2, 3, 6]


def test_one_row_that_several_point_at_stays_one():
    # given
    receiver = st.shared(snapshots(Person), key="receiver")
    letters = st.lists(snapshots(Letter, receiver=receiver), min_size=2, max_size=2)
    # when
    person = simplest(snapshots(Person, sent=letters))
    # then
    assert person.id == 1
    assert each(person.sent, "receiver_id") == [2, 2]
    assert each(each(person.sent, "receiver"), "id") == [2, 2]


def test_rows_without_a_key_are_left_as_they_are():
    # given
    seats = st.just([Seat.stub(), Seat.stub()])
    # when
    team = simplest(snapshots(Team, seats=seats))
    # then
    assert each(team.seats, "team_id") == [team.id] * 2


@pytest.mark.parametrize(
    ("rows", "ids"),
    [
        ((snapshots(Seat, id=st.just(1)), snapshots(Seat)), [1, 2]),
        ((snapshots(Seat), snapshots(Seat, id=st.just(1))), [2, 1]),
    ],
)
def test_a_drawn_key_gives_way_to_one_that_the_test_gave(rows, ids):
    # when
    team = simplest(snapshots(Team, seats=st.tuples(*rows).map(list)))
    # then
    assert each(team.seats, "id") == ids


def test_the_row_itself_gives_way_to_a_key_that_the_test_gave():
    # given: at any depth
    letters = st.tuples(snapshots(Letter, receiver=NAMED))
    reports = st.tuples(snapshots(Person, sent=letters))
    # when
    person = simplest(snapshots(Person, reports=reports))
    # then
    assert contradictions(person) == []
    assert person.reports[0].sent[0].receiver_id == 1
    assert person.id != 1


def test_what_is_no_row_is_refused_as_stub_does():
    # when / then
    with pytest.raises(UsageError, match="takes Seat stubs, not int"):
        simplest(snapshots(Team, seats=st.just([5])))


def test_no_float_is_unequal_to_itself():
    # when / then: `simplest` raises when no example is
    with pytest.raises(NoSuchExample):
        simplest(snapshots(Mark), lambda mark: mark.share != mark.share)


def test_a_key_that_the_test_gives_twice_is_a_mistake():
    # given
    seats = st.lists(snapshots(Seat, id=st.just(1)), min_size=2, max_size=2)
    # when / then
    with pytest.raises(UsageError, match="got the same Seat twice"):
        simplest(snapshots(Team, seats=seats))


@given(operations(Order))
def test_keys_and_the_version_are_not_written(ops):
    # when / then
    assert columns_of(ops) <= {"status", "total"}


@given(snapshots(Order, user=snapshots(User)))
def test_a_related_row_gives_its_key(order):
    # when / then
    assert order.user_id == order.user.id


@given(snapshots(Everything), snapshots(Everything))
def test_a_row_equals_itself(one, other):
    # when / then
    assert contents(one) == contents(one)
    assert (one == other) == (contents(one) == contents(other))


@given(snapshots(Everything), operations(Everything))
def test_operations_can_be_written(row, ops):
    # when
    changes = row.set(*ops)
    # then
    assert repr(changes) == f"<Changes: {len(ops[:1])} row(s), 0 event(s)>"


@pytest.mark.parametrize(
    "wanted",
    [
        lambda op: op.kind == "add",
        lambda op: op.kind == "to" and op.value is None,
    ],
)
def test_operations_reach_every_kind_of_write(wanted):
    # when / then: `simplest` raises when no example has it
    assert simplest(operations(Everything).filter(bool), lambda ops: wanted(ops[0]))


def test_nothing_is_added_to_a_column_that_may_have_no_value():
    # when / then
    with pytest.raises(NoSuchExample):
        simplest(
            operations(Everything).filter(bool),
            lambda ops: (ops[0].kind, ops[0].ref.name) == ("add", "maybe"),
        )


def test_a_nullable_column_is_drawn_without_a_value_too():
    # when / then
    assert simplest(snapshots(Order), lambda row: row.user_id is None)
    assert simplest(snapshots(Order), lambda row: row.user_id is not None)


def test_a_field_that_does_not_exist_is_refused_at_once():
    # when / then
    with pytest.raises(UsageError, match=r"snapshots\(Hold\) got 'seat'"):
        snapshots(Hold, seat=st.none())


@given(snapshots(Hold))
def test_a_child_on_its_own_has_no_parent(hold):
    # when / then
    assert hold.expires_at.utcoffset() == timedelta(0)
    with pytest.raises(UsageError, match="seat_id"):
        _ = hold.seat_id


@given(snapshots(Ticket))
def test_a_key_that_must_point_somewhere_does(ticket):
    # when / then
    assert ticket.booking_id != ticket.id
