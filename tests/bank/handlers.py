from typing import Protocol

from platina import Bound, ProcessContext, RetryLater, process
from tests.bank.models import Payment, PaymentEnded, PaymentRequested, PaymentSeen, State
from tests.bank.usecases import confirm, refuse

NOTHING_LEFT = "nothing left to pay"


class Bank(Protocol):
    async def approve(self, payment: object, amount: int, key: str) -> str | None:
        """The approval, or ``None`` when the bank refuses."""
        ...


class Mailer:
    """Keeps what it sends."""

    def __init__(self) -> None:
        self.sent: list[tuple[object, State]] = []

    async def send(self, payment: object, state: State) -> None:
        self.sent.append((payment, state))


@process(on=PaymentRequested, timeout="500ms", retry=RetryLater(max_attempts=3, within="1h"))
async def approve(event: PaymentRequested, ctx: ProcessContext, bank: Bank) -> Bound | None:
    approval = await bank.approve(event.payment_id, event.amount, ctx.idempotency_key)
    if approval == NOTHING_LEFT:
        return None
    payment = Payment.ref(event.payment_id)
    if approval is None:
        return refuse.bind(payment=payment)
    return confirm.bind(payment=payment, approval=approval)


@process(on=(PaymentEnded, PaymentSeen))
async def tell(event: PaymentEnded | PaymentSeen, mailer: Mailer) -> None:
    state = event.state if isinstance(event, PaymentEnded) else State.REQUESTED
    await mailer.send(event.payment_id, state)
