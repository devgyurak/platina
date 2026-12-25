from collections.abc import Sequence

from platina import Changes, Id, emit, insert, then, usecase
from tests.bank.models import (
    AlreadyEnded,
    Layout,
    Line,
    Payment,
    PaymentEnded,
    PaymentRequested,
    PaymentSeen,
    Receipt,
    State,
    TooEarly,
)


@usecase
def request(amount: int) -> Changes:
    payment = Payment(amount=amount)
    requested = PaymentRequested(payment_id=payment.id, amount=amount)
    return (insert(payment) + emit(requested)).returning(payment.id)


@usecase
def ask_again(payment: Payment, amount: int) -> Changes:
    return payment.set(Payment.amount.to(amount)) + emit(
        PaymentRequested(payment_id=payment.id, amount=amount)
    )


@usecase
def confirm(payment: Payment, approval: str) -> Changes:
    if payment.state is not State.REQUESTED:
        raise AlreadyEnded(payment.id)
    layout = Layout((Line(text="paid", times=payment.amount),), State.CONFIRMED)
    return (
        payment.set(Payment.state.to(State.CONFIRMED), Payment.approval.to(approval))
        + emit(PaymentEnded(payment_id=payment.id, state=State.CONFIRMED))
        + then(write_receipt.bind(payment=Payment.ref(payment.id), layout=layout))
    )


@usecase
def refuse(payment: Payment) -> Changes:
    if payment.state is not State.REQUESTED:
        raise AlreadyEnded(payment.id)
    ended = PaymentEnded(payment_id=payment.id, state=State.REFUSED)
    return payment.set(Payment.state.to(State.REFUSED)) + emit(ended)


@usecase
def write_receipt(payment: Payment, layout: Layout, copies: int = 1) -> Changes:
    text = " ".join(line.text * copies for line in layout.lines)
    receipt = Receipt(payment_id=payment.id, text=f"{text} {payment.amount} {layout.state.value}")
    return insert(receipt)


@usecase
def receipts(ids: Sequence[Id[Payment]]) -> Changes:
    """A receipt for each, by a use case of its own."""
    changes = Changes()
    for one in ids:
        layout = Layout((), State.REQUESTED)
        changes += then(write_receipt.bind(payment=Payment.ref(one), layout=layout))
    return changes


@usecase
def settle(payment: Payment) -> Changes:
    if payment.state is State.REQUESTED:
        raise TooEarly(payment.id)
    return payment.set(Payment.approval.to("settled"))


@usecase
def settle_later(payment: Payment) -> Changes:
    return then(settle.bind(payment=Payment.ref(payment.id)))


@usecase
def see(payment_id: Id[Payment]) -> Changes:
    return emit(PaymentSeen(payment_id=payment_id))
