"""The use cases of the venue."""

from collections.abc import Sequence
from datetime import timedelta
from typing import Annotated, Protocol

from platina import (
    INJECTED,
    Changes,
    Id,
    Load,
    Now,
    Retry,
    RowSet,
    SetOp,
    chain,
    insert,
    step,
    usecase,
)
from tests.venue.models import (
    Booking,
    BookingStatus,
    Coupon,
    Customer,
    Hold,
    Redemption,
    Seat,
    Show,
    Ticket,
)

HOLD = timedelta(minutes=15)


class CouponNotApplicable(Exception): ...


class InsufficientBalance(Exception): ...


class SeatUnavailable(Exception): ...


# --------------------------------------------------------------------------- 3. coupon, then payment


def redemptions_by(booking: Booking, coupon: Coupon) -> RowSet[Redemption]:
    return Redemption.where(
        Redemption.coupon_id == coupon.id, Redemption.customer_id == booking.customer_id
    )


def payer(booking: Booking) -> Customer:
    return Customer.ref(booking.customer_id)


redeemed_load = Load.after(redemptions_by)
payer_load = Load.after(payer)


@step
def apply_coupon(booking: Booking, coupon: Coupon, redeemed: Sequence[Redemption]) -> Changes:
    if not coupon.active:  # R3.1
        raise CouponNotApplicable(coupon.id)
    ops: list[SetOp[Coupon]] = []
    if coupon.usage_limit is not None:  # R3.2
        if coupon.used >= coupon.usage_limit:
            raise CouponNotApplicable(coupon.id)
        ops.append(Coupon.used.add(1))
    if coupon.single_use:  # R3.4
        ops.append(Coupon.active.to(False))
    changes = booking.set(Booking.total.to(booking.total * (1 - coupon.rate))) + coupon.set(*ops)
    if coupon.once_per_customer:  # R3.3
        if redeemed:
            raise CouponNotApplicable(coupon.id)
        changes += insert(Redemption(coupon_id=coupon.id, customer_id=booking.customer_id))
    return changes


@step
def pay(booking: Booking, customer: Customer) -> Changes:
    if customer.balance < booking.total:
        raise InsufficientBalance(customer.id)
    return booking.set(Booking.status.to(BookingStatus.PAID)) + customer.set(
        Customer.balance.add(-booking.total)
    )


@usecase(retry=Retry(max_attempts=10))
def checkout(
    booking: Booking,
    coupon: Coupon,
    customer: Annotated[Customer, payer_load] = INJECTED,
    redeemed: Annotated[Sequence[Redemption], redeemed_load] = INJECTED,
) -> Changes:
    with chain(booking, customer) as (c, booking, customer):
        c.run(apply_coupon, booking, coupon, redeemed)
        c.run(pay, booking, customer)  # R3.5; a failed payment rolls everything back (R3.6)
    return c.changes


class Meeting(Protocol):
    def wait(self) -> object: ...


def redemptions_of(coupon: Coupon, customer_id: Id[Customer]) -> RowSet[Redemption]:
    return Redemption.where(
        Redemption.coupon_id == coupon.id, Redemption.customer_id == customer_id
    )


redemptions_load = Load.after(redemptions_of)


@usecase(retry=Retry(max_attempts=10))
def redeem(
    coupon: Coupon,
    customer_id: Id[Customer],
    meeting: Meeting,
    redeemed: Annotated[Sequence[Redemption], redemptions_load] = INJECTED,
) -> Changes:
    """R3.3 alone: two runs write no row that both write. It is not pure: the test decides at
    ``meeting`` that both have read before one of them writes."""
    meeting.wait()
    if redeemed:
        raise CouponNotApplicable(coupon.id)
    return insert(Redemption(coupon_id=coupon.id, customer_id=customer_id))


# --------------------------------------------------------------------------- 5. seat reservation


def other_holds(seat: Seat, customer_id: Id[Customer], now: Now) -> RowSet[Hold]:
    return Hold.where(
        Hold.seat_id == seat.id, Hold.customer_id != customer_id, Hold.expires_at >= now
    )


def seats_near(seat: Seat, show: Show) -> RowSet[Seat]:
    reach = show.min_distance
    return Seat.where(
        Seat.show_id == seat.show_id,
        Seat.id != seat.id,
        Seat.x > seat.x - reach,
        Seat.x < seat.x + reach,
        Seat.y > seat.y - reach,
        Seat.y < seat.y + reach,
    )


with_bookings = Seat.tickets.load(Ticket.booking)
other_holds_load = Load.after(other_holds)
seats_near_load = Load.after(seats_near).load(with_bookings, Seat.holds)

type SoldSeat = Annotated[Seat, Load(with_bookings)]
type OtherHolds = Annotated[Sequence[Hold], other_holds_load]
type NearSeats = Annotated[Sequence[Seat], seats_near_load]


def _is_sold(seat: Seat) -> bool:
    return any(ticket.booking.status is not BookingStatus.CANCELLED for ticket in seat.tickets)


@usecase(retry=Retry(max_attempts=10))
def hold_seat(
    seat: SoldSeat,
    show: Show,
    customer_id: Id[Customer],
    holds: OtherHolds = INJECTED,
    near: NearSeats = INJECTED,
    now: Now = INJECTED,
) -> Changes:
    if seat.show_id != show.id or (seat.blocked and not show.allow_blocked):  # R5.1
        raise SeatUnavailable(seat.id)
    if holds or _is_sold(seat):  # R5.2
        raise SeatUnavailable(seat.id)
    for other in near:  # R5.3
        held = any(one.expires_at >= now and one.customer_id != customer_id for one in other.holds)
        distance = (other.x - seat.x) ** 2 + (other.y - seat.y) ** 2
        if distance < show.min_distance**2 and (held or _is_sold(other)):
            raise SeatUnavailable(seat.id)
    hold = Hold(customer_id=customer_id, expires_at=now + HOLD)
    return seat.set(Seat.holds.add(hold))  # R5.4
