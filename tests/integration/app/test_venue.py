"""Use cases 3 and 5 of spike 0002 through ``App`` on PostgreSQL: their rules read rows that only
the run can name (#83, ADR-0011)."""

from decimal import Decimal

import pytest

from tests.support.commits import key
from tests.support.market import round_trips
from tests.support.venue import (
    CANCELLED,
    FAR,
    FREE,
    NEAR,
    SOLD,
    Venue,
    buying,
    fill_venue,
    holding,
    redeeming,
)
from tests.venue.models import Booking, Coupon, Customer, Hold, Redemption
from tests.venue.usecases import CouponNotApplicable, InsufficientBalance, SeatUnavailable

both = pytest.mark.parametrize("variant", ["run", "run_sync"])


@pytest.fixture
def venue(templates):
    with templates.copy(fill_venue) as dsn:
        yield Venue(dsn)


# --------------------------------------------------------------------------- 3. coupon, then payment


@both
def test_a_checkout_charges_the_discounted_total_and_counts_the_use(venue, variant):
    # when: R3.2, R3.5
    venue.run(variant, buying(11, "last"))
    # then
    assert venue.rows(Booking, "status", "total")[0] == ("paid", Decimal(45))
    assert venue.rows(Customer, "balance")[0] == (Decimal(55),)
    assert venue.rows(Coupon, "used")[1] == (3,)


def test_a_single_use_coupon_is_deactivated(venue):
    # when: R3.4
    venue.run("run", buying(11, "single"))
    # then
    assert venue.rows(Coupon, "active")[3] == (False,)


@pytest.mark.parametrize("code", ["old", "last", "single", "once"])
def test_a_coupon_that_is_used_up_is_refused(venue, code):
    # given: R3.1, R3.2, R3.3, R3.4; the first use of ``old`` is refused already
    venue.together(buying(11, code))
    # when / then
    with pytest.raises(CouponNotApplicable):
        venue.run("run", buying(14, code))
    assert venue.rows(Booking, "status")[3] == ("pending",)


def test_another_customer_may_use_a_coupon_that_is_once_per_customer(venue):
    # when: R3.3
    venue.run("run", buying(11, "once"))
    venue.run("run", buying(12, "once"))
    # then
    assert sorted(venue.rows(Redemption, "coupon_id", "customer_id")) == [
        (key(23), key(1)),
        (key(23), key(2)),
    ]


def test_a_failed_payment_consumes_nothing_of_the_coupon(venue):
    # when: R3.6
    with pytest.raises(InsufficientBalance):
        venue.run("run", buying(13, "last"))
    # then
    assert venue.rows(Coupon, "used")[1] == (2,)


def test_two_checkouts_at_once_race_for_the_last_use(venue):
    # when: R3.7
    ended = venue.together(buying(11, "last"), buying(12, "last"))
    # then
    assert ended == ["CouponNotApplicable", "committed"]


@pytest.mark.parametrize(
    ("customers", "ended"),
    [((1, 1), ["CouponNotApplicable", "committed"]), ((1, 2), ["committed", "committed"])],
)
def test_two_uses_that_both_found_none_and_share_no_row(venue, customers, ended):
    # when: R3.3
    found = venue.together(*redeeming(customers))
    # then
    assert found == ended
    assert len(venue.rows(Redemption, "id")) == ended.count("committed")


# --------------------------------------------------------------------------- 5. seat reservation


@both
def test_a_free_seat_is_held(venue, variant):
    # when: R5.4
    result = venue.run(variant, holding(FREE, 1))
    # then
    assert venue.rows(Hold, "seat_id", "customer_id") == [(key(FREE), key(1))]
    assert not result.already_done


@pytest.mark.parametrize("seat", [SOLD, 56])
def test_a_sold_or_a_blocked_seat_is_refused(venue, seat):
    # when / then: R5.1, R5.2
    with pytest.raises(SeatUnavailable):
        venue.run("run", holding(seat, 1))


def test_a_ticket_of_a_cancelled_booking_leaves_the_seat_free(venue):
    # when: R5.2
    venue.run("run", holding(CANCELLED, 1))
    # then
    assert venue.rows(Hold, "seat_id") == [(key(CANCELLED),)]


@pytest.mark.parametrize(
    ("held", "by", "minutes", "ended"),
    [
        pytest.param(FREE, 2, 5, ["SeatUnavailable"], id="another's hold"),
        pytest.param(FREE, 2, -5, ["committed"], id="another's hold that ended"),
        pytest.param(FREE, 1, 5, ["committed"], id="a hold of the same customer"),
        pytest.param(NEAR, 2, 5, ["SeatUnavailable"], id="a seat too near"),
        pytest.param(NEAR, 2, -5, ["committed"], id="a hold too near that ended"),
        pytest.param(FAR, 2, 5, ["committed"], id="a seat far away"),
    ],
)
def test_a_hold_that_is_in_force_blocks_its_seat_and_those_near(venue, held, by, minutes, ended):
    # given: R5.2, R5.3
    venue.hold(held, by, minutes=minutes)
    # when / then
    assert venue.together(holding(FREE, 1)) == ended


@pytest.mark.parametrize("other", [FREE, NEAR])
def test_two_holds_at_once_of_one_seat_or_of_two_too_near(venue, other):
    # when: R5.5, the second with no row that both write
    ended = venue.together(holding(FREE, 1), holding(other, 2))
    # then
    assert ended == ["SeatUnavailable", "committed"]


def test_the_row_sets_and_their_relations_are_one_round_trip(venue):
    # when
    with round_trips() as sent:
        venue.run("run", holding(FREE, 1))
    # then: the seat and the show; the row sets with their relations; the commit
    assert len(sent) == 3
