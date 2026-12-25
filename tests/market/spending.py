from datetime import datetime

from platina import Col, Entity, Id, Ops, column, embedded, pk, projection, version_column
from tests.market.events import OrderNoted, OrderPaid, UserGreeted
from tests.market.models import Money, Order, User


class UserSpending(Entity, table="user_spending"):
    user_id: Col[Id[User]] = pk(generated="projection")
    total: Col[Money] = embedded(prefix="total_")
    payments: Col[int]
    greetings: Col[int]
    paid_at: Col[datetime | None]
    last: Col[str] = column(default="nothing")
    version: Col[int] = version_column()


class OrderNotes(Entity, table="order_notes"):
    order_id: Col[Id[Order]] = pk(generated="projection")
    notes: Col[int]


class NotesByText(Entity, table="notes_by_text"):
    text: Col[str] = pk(generated="projection")
    notes: Col[int]


@projection(on=OrderPaid, into=UserSpending, key=OrderPaid.user_id)
def user_spending(event: OrderPaid) -> Ops[UserSpending]:
    return (
        UserSpending.total.path(Money.amount).add(event.total.amount),
        UserSpending.payments.add(1),
        UserSpending.paid_at.to(event.paid_at),
        UserSpending.last.to("paid"),
    )


@projection(on=UserGreeted, into=UserSpending, key=UserGreeted.user_id)
def user_greetings(event: UserGreeted) -> Ops[UserSpending]:
    return (UserSpending.greetings.add(1),)


@projection(on=OrderNoted, into=OrderNotes, key=OrderNoted.order_id)
def order_notes(event: OrderNoted) -> Ops[OrderNotes]:
    return (OrderNotes.notes.add(1),)


@projection(
    on=OrderNoted,
    into=NotesByText,
    key=lambda event: event.note,
    allow_hot_key="a test of a row that every run writes",
)
def notes_by_text(event: OrderNoted) -> Ops[NotesByText]:
    """Only the first note of a run is counted."""
    return (NotesByText.notes.add(1),) if event.note == "first" else ()
