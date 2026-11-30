# ruff: noqa: E711, SIM300 - comparisons with None are what this spike probes
"""Spike 0008: every line of the question, run directly under each variant (`reveal_type`).

Copied into each variant directory by run.sh; the verdicts are read from the raw output.
"""

from datetime import datetime
from decimal import Decimal
from enum import IntEnum, StrEnum
from typing import reveal_type

from domain import Item, Money, Order, OrderStatus, Payment, PaymentMethod, User, Wallet
from lib import Check, Col, Entity, Id, column, pk


def opt_dt() -> datetime | None: ...


def opt_str() -> str | None: ...


class Prio(IntEnum):
    LOW = 1
    HIGH = 2


class Code(StrEnum):
    A = "a"
    B = "b"


class Ticket(Entity, table="tickets"):
    id: Col[Id[Ticket]] = pk(generated="uuid7")
    prio: Col[Prio] = column()
    code: Col[Code | None] = column(default=None)
    status: Col[OrderStatus] = column(default=OrderStatus.PENDING)
    other_prio: Col[Prio] = column()


# N1 - null tests on nullable columns (accepted)
reveal_type(Order.paid_with.is_null())  # N1a enum | None
reveal_type(Order.paid_at.is_null())  # N1b datetime | None
reveal_type(Order.user_id.is_not_null())  # N1c Id[User] | None (nullable fk)
reveal_type(Payment.provider_ref.is_null())  # N1d str | None
reveal_type(User.default_address_id.is_not_null())  # N1e Id[Address] | None
reveal_type(Order.where(Order.paid_with.is_null()))  # N1f inside a receiver
# N2 - null tests on non-null columns (to be rejected)
reveal_type(Order.number.is_null())  # N2a str
reveal_type(Order.status.is_null())  # N2b enum
reveal_type(Order.total.is_null())  # N2c embedded Money
reveal_type(Order.total.path(Money.amount).is_not_null())  # N2d path, Decimal
reveal_type(Order.version.is_null())  # N2e int
reveal_type(Item.order_id.is_null())  # N2f parent_fk
reveal_type(Payment.method.is_not_null())  # N2g enum
# N3 - `== None` / `!= None` (to be rejected)
reveal_type(Order.paid_with == None)  # N3a nullable ==
reveal_type(Order.paid_with != None)  # N3b nullable !=
reveal_type(Order.number == None)  # N3c non-null ==
reveal_type(Order.number != None)  # N3d non-null !=
reveal_type(None == Order.paid_with)  # N3e None on the left
# N4 - ordering against None (to be rejected)
reveal_type(Order.paid_at >= None)  # N4a nullable >=
reveal_type(Order.paid_at < None)  # N4b nullable <
reveal_type(Order.expires_at >= None)  # N4c non-null >=
# N5 - where a predicate is required
reveal_type(Order.where(Order.paid_with == None))  # N5a nullable
reveal_type(Order.where(Order.number == None))  # N5b non-null
reveal_type(Check(lambda: Order.paid_at == None))  # N5c Check
# N6 - regression: the decided comparisons of #51 on nullable columns
reveal_type(Order.paid_with == PaymentMethod.CARD)  # N6a value
reveal_type(Order.paid_at >= datetime(2026, 1, 1))  # N6b value ordering
reveal_type(Order.user_id == Wallet.user_id)  # N6c nullable vs non-null column
reveal_type(Wallet.user_id == Order.user_id)  # N6d non-null vs nullable column
reveal_type(Order.user_id == Order.user_id)  # N6e nullable vs nullable
reveal_type(Order.paid_with.in_([PaymentMethod.CARD]))  # N6f in_
# N7 - class access of a nullable column
reveal_type(Order.paid_with)  # N7a
reveal_type(Order.paid_with.to(None))  # N7b assigning NULL stays allowed
# N8 - ordering on an enum column (decision 3: to be rejected, IntEnum and StrEnum included)
reveal_type(Order.status >= OrderStatus.PENDING)  # N8a plain Enum
reveal_type(Order.paid_with < PaymentMethod.CARD)  # N8b nullable plain Enum
reveal_type(Ticket.prio > Prio.LOW)  # N8c IntEnum
reveal_type(Ticket.code <= Code.A)  # N8d nullable StrEnum
reveal_type(Ticket.prio < Ticket.other_prio)  # N8e enum column against enum column
reveal_type(Ticket.prio == Prio.LOW)  # N8f equality stays a predicate
reveal_type(Order.where(Order.status >= OrderStatus.PENDING))  # N8g where a predicate is required
reveal_type(Ticket.prio.in_([Prio.LOW]))  # N8h in_ stays a predicate
# N9 - comparisons on an embedded value column (decision 4: to be rejected; path(...) only)
reveal_type(Order.total >= Money(Decimal(1)))  # N9a ordering
reveal_type(Order.total == Money(Decimal(1)))  # N9b equality
reveal_type(Wallet.balance < Order.total)  # N9c column against column
reveal_type(Order.where(Order.total == Money(Decimal(1))))  # N9d where a predicate is required
reveal_type(Order.total.path(Money.amount) >= Decimal(0))  # N9e a path stays a predicate
reveal_type(Order.total.to(Money(Decimal(1))))  # N9f whole-value write unchanged
reveal_type(Order.number >= "A")  # N9g a str column stays a predicate
# N10 - optional-typed operands (independent reproduction, items 1, 2, 5)
reveal_type(Order.paid_at >= opt_dt())  # N10a nullable column, ordering, `datetime | None`
reveal_type(Order.where(Order.paid_at >= opt_dt()))  # N10b
reveal_type(Order.paid_at == opt_dt())  # N10c nullable column, equality
reveal_type(Order.where(Order.paid_at == opt_dt()))  # N10d
reveal_type(Order.number == opt_str())  # N10e non-null column, `str | None` (spike 0006 shape)
reveal_type(Order.where(Order.number == opt_str()))  # N10f
reveal_type(Order.paid_with.in_([None]))  # N10g IN (NULL) never matches
# N11 - operand-keyed shapes (independent reproduction, round 2: E8b / E9)
reveal_type(Order.version >= Prio.LOW)  # N11a int column against an IntEnum member
reveal_type(Order.number >= Code.A)  # N11b str column against a StrEnum member
reveal_type(Ticket.prio > 1)  # N11c IntEnum column against an int
reveal_type(PaymentMethod.CARD > Order.paid_with)  # N11d reflected, plain Enum on the left
reveal_type(Prio.LOW > Ticket.prio)  # N11e reflected, IntEnum on the left
reveal_type(Ticket.prio < Ticket.code)  # N11f enum column against a nullable enum column
reveal_type(Order.where(Order.paid_with < PaymentMethod.CARD))  # N11g nullable enum in where
reveal_type(Money(Decimal(1)) == Order.total)  # N11h reflected, value on the left
