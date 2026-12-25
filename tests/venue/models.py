"""The declarations of the venue."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from platina import (
    Col,
    Entity,
    Finder,
    Id,
    Index,
    Owned,
    Rel,
    Repository,
    column,
    fk,
    many_to_one,
    owns_many,
    parent_fk,
    pk,
    version_column,
)


class BookingStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    CANCELLED = "cancelled"


class Customer(Entity, table="customers", aggregate_root=True):
    id: Col[Id[Customer]] = pk()
    balance: Col[Decimal]


class Coupon(Entity, table="coupons", aggregate_root=True):
    id: Col[Id[Coupon]] = pk()
    code: Col[str] = column(unique=True)
    rate: Col[Decimal]
    active: Col[bool] = column(default=True)
    usage_limit: Col[int | None] = column(default=None)
    used: Col[int] = column(default=0)
    once_per_customer: Col[bool] = column(default=False)
    single_use: Col[bool] = column(default=False)


class Redemption(Entity, table="redemptions", aggregate_root=True):
    id: Col[Id[Redemption]] = pk()
    coupon_id: Col[Id[Coupon]] = fk(lambda: Coupon)
    customer_id: Col[Id[Customer]] = fk(lambda: Customer)

    class Meta:
        indexes = (Index(lambda: (Redemption.coupon_id, Redemption.customer_id)),)


class Booking(Entity, table="bookings", aggregate_root=True):
    id: Col[Id[Booking]] = pk()
    customer_id: Col[Id[Customer]] = fk(lambda: Customer)
    status: Col[BookingStatus] = column(default=BookingStatus.PENDING)
    total: Col[Decimal]


class Show(Entity, table="shows", aggregate_root=True):
    id: Col[Id[Show]] = pk()
    allow_blocked: Col[bool] = column(default=False)
    min_distance: Col[int] = column(default=0)


class Seat(Entity, table="seats", aggregate_root=True):
    id: Col[Id[Seat]] = pk()
    show_id: Col[Id[Show]] = fk(lambda: Show)
    x: Col[int]
    y: Col[int]
    blocked: Col[bool] = column(default=False)
    version: Col[int] = version_column()
    tickets: Owned[list[Ticket]] = owns_many(lambda: Ticket.seat_id)
    holds: Owned[list[Hold]] = owns_many(lambda: Hold.seat_id)


class Ticket(Entity, table="tickets"):
    id: Col[Id[Ticket]] = pk()
    seat_id: Col[Id[Seat]] = parent_fk(lambda: Seat)
    booking_id: Col[Id[Booking]] = fk(lambda: Booking)
    booking: Rel[Booking] = many_to_one(via=lambda: Ticket.booking_id)


class Hold(Entity, table="holds"):
    id: Col[Id[Hold]] = pk()
    seat_id: Col[Id[Seat]] = parent_fk(lambda: Seat)
    customer_id: Col[Id[Customer]] = fk(lambda: Customer)
    expires_at: Col[datetime]


class Coupons(Repository[Coupon]):
    by_code = Finder(Coupon.code)


coupons = Coupons()
