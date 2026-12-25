from dataclasses import dataclass
from enum import Enum

from platina import (
    Col,
    DomainError,
    Entity,
    Id,
    RetryLater,
    column,
    event,
    fk,
    pk,
    value,
    version_column,
)


class State(Enum):
    REQUESTED = "requested"
    CONFIRMED = "confirmed"
    REFUSED = "refused"
    CANCELLED = "cancelled"


class Payment(Entity, table="payments", aggregate_root=True):
    id: Col[Id[Payment]] = pk()
    amount: Col[int]
    state: Col[State] = column(default=State.REQUESTED)
    approval: Col[str | None] = column(default=None)
    version: Col[int] = version_column()


class Receipt(Entity, table="receipts", aggregate_root=True):
    id: Col[Id[Receipt]] = pk()
    payment_id: Col[Id[Payment]] = fk(lambda: Payment)
    text: Col[str]
    version: Col[int] = version_column()


@event(aggregate=lambda: PaymentRequested.payment_id)
class PaymentRequested:
    payment_id: Col[Id[Payment]]
    amount: Col[int]


@event(aggregate=lambda: PaymentEnded.payment_id)
class PaymentEnded:
    payment_id: Col[Id[Payment]]
    state: Col[State]


@event(aggregate=lambda: PaymentSeen.payment_id, ordered=False)
class PaymentSeen:
    payment_id: Col[Id[Payment]]


@value
class Line:
    text: Col[str]
    times: Col[int]


@dataclass(frozen=True)
class Layout:
    lines: tuple[Line, ...]
    state: State
    footer: str | None = None


class AlreadyEnded(DomainError): ...


class TooEarly(DomainError, retry_later=RetryLater(max_attempts=3, within="1h")): ...
