from platina import INJECTED, Changes, Id, Now, emit, usecase
from tests.market.events import OrderNoted, OrderPaid, OrderSeen, UserGreeted
from tests.market.models import Order, OrderStatus, User
from tests.market.usecases import MergeableOrder


@usecase
def pay(order: Order, user_id: Id[User], now: Now = INJECTED) -> Changes:
    paid = OrderPaid(order_id=order.id, user_id=user_id, total=order.total, paid_at=now)
    return order.set(Order.status.to(OrderStatus.PAID)) + emit(paid)


@usecase
def note(order_id: Id[Order], user_id: Id[User]) -> Changes:
    """Loads and writes nothing."""
    return (
        emit(OrderNoted(order_id=order_id, note="first"))
        + emit(UserGreeted(user_id=user_id, note="hello"))
        + emit(OrderNoted(order_id=order_id, note="second"))
    )


@usecase
def see(order_id: Id[Order]) -> Changes:
    return emit(OrderSeen(order_id=order_id))


@usecase
def cancel(order: MergeableOrder) -> Changes:
    """An event of an order that is gone afterwards."""
    return emit(OrderNoted(order_id=order.id, note="cancelled")) + order.delete()
