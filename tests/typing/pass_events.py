"""Events infer as designed under pyright and mypy (#9 part B2).

``@event`` carries ``dataclass_transform(kw_only_default=True, frozen_default=True)``: a keyword
constructor over bare ``Col[T]`` fields, ``Column[Event, T]`` on the class, ``T`` on the instance,
and hashable instances. ``column`` is a field specifier at the type level, so both checkers see
the same constructor for a field that has one; Phase 1a rejects such a field when the class is
decorated, and that it type-checks is an accepted residual gap (design 8.2).
"""

from datetime import datetime
from decimal import Decimal
from typing import assert_type

from platina import Col, Column, Entity, Id, column, event, pk, server_now, value


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()


@event(aggregate=lambda: OrderPaid.order_id)
class OrderPaid:
    order_id: Col[Id[Order]]
    total: Col[Money]


def events(oid: Id[Order]) -> None:
    ev = OrderPaid(order_id=oid, total=Money(amount=Decimal(1)))

    assert_type(OrderPaid.order_id, Column[OrderPaid, Id[Order]])
    assert_type(ev.order_id, Id[Order])
    assert_type(ev.total, Money)
    assert_type({ev}, set[OrderPaid])


@event(aggregate=lambda: Specified.order_id)
class Specified:  # the accepted residual gap: type-checks, rejected when decorated
    order_id: Col[Id[Order]]
    note: Col[str] = column()
    count: Col[int] = column(default=0)
    stamp: Col[datetime] = column(server_default=server_now())


def specified(oid: Id[Order]) -> None:
    assert_type(Specified(order_id=oid, note="n"), Specified)
    assert_type(Specified(order_id=oid, note="n", count=1), Specified)
