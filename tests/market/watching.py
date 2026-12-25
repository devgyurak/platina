from datetime import date

from platina import Col, Entity, Id, Ops, embedded, pk, projection
from tests.market.events import OrderPaid, OrderSeen
from tests.market.models import Money, Order


class OrderViews(Entity, table="order_views"):
    order_id: Col[Id[Order]] = pk(generated="projection")
    views: Col[int]


class DailyPayments(Entity, table="daily_payments"):
    day: Col[date] = pk(generated="projection")
    payments: Col[int]
    total: Col[Money] = embedded(prefix="total_")


@projection(on=OrderSeen, into=OrderViews, key=OrderSeen.order_id, mode="async")
def order_views(event: OrderSeen) -> Ops[OrderViews]:
    return (OrderViews.views.add(1),)


@projection(on=OrderPaid, into=DailyPayments, key=lambda e: e.paid_at.date(), mode="async")
def daily_payments(event: OrderPaid) -> Ops[DailyPayments]:
    return (
        DailyPayments.payments.add(1),
        DailyPayments.total.path(Money.amount).add(event.total.amount),
    )
