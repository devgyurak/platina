from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from platina import Col, Id, event
from tests.market.models import Money, Order, OrderStatus, User


@event(aggregate=lambda: OrderPaid.order_id)
class OrderPaid:
    order_id: Col[Id[Order]]
    user_id: Col[Id[User]]
    total: Col[Money]
    paid_at: Col[datetime]


@event(aggregate=lambda: OrderNoted.order_id)
class OrderNoted:
    order_id: Col[Id[Order]]
    note: Col[str]


@event(aggregate=lambda: UserGreeted.user_id)
class UserGreeted:
    user_id: Col[Id[User]]
    note: Col[str]


@event(aggregate=lambda: OrderSeen.order_id, ordered=False)
class OrderSeen:
    order_id: Col[Id[Order]]


@event(aggregate=lambda: Measured.order_id, ordered=False)
class Measured:
    """A field of every kind."""

    order_id: Col[Id[Order]]
    trace: Col[UUID]
    count: Col[int]
    ratio: Col[float]
    exact: Col[Decimal]
    text: Col[str]
    yes: Col[bool]
    day: Col[date]
    at: Col[datetime]
    status: Col[OrderStatus]
    price: Col[Money | None]
    maybe: Col[int | None]
