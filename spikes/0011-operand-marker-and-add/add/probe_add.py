"""`.add()` probe: which columns each shape accepts (one line per case; read both checkers' output)."""

from decimal import Decimal
from enum import Enum, IntEnum, StrEnum
from typing import assert_type
from uuid import UUID

from platina import Col, Entity, Id, column, embedded, fk, pk, value, version_column
from platina.core.changes.types import Op


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class Status(Enum):
    OPEN = "open"


class Rank(IntEnum):
    LOW = 1


class Code(StrEnum):
    A = "a"


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


class Counter(Entity, table="counters"):
    id: Col[int] = pk(generated="identity")


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    counter_id: Col[int] = fk(lambda: Counter)
    quantity: Col[int]
    ratio: Col[float]
    price: Col[Decimal]
    number: Col[str]
    paid: Col[bool]
    status: Col[Status]
    rank: Col[Rank]
    code: Col[Code]
    discount: Col[int | None]
    total: Col[Money] = embedded(prefix="total_")
    version: Col[int] = version_column()


def ok() -> None:
    assert_type(Order.quantity.add(1), Op[Order])  # A1
    assert_type(Order.ratio.add(1.5), Op[Order])  # A2
    assert_type(Order.ratio.add(1), Op[Order])  # A3 int promoted to float
    assert_type(Order.price.add(Decimal(1)), Op[Order])  # A4
    assert_type(
        Order.total.path(Money.amount).add(Decimal(1)), Op[Order]
    )  # A5 the increment through a path
    Counter.id.add(1)  # A6 identity key Col[int]: types cannot tell (run-time rule)
    Order.counter_id.add(1)  # A7 fk to an identity key, Col[int]: same
    Order.version.add(1)  # A8 version Col[int]: same


def rejected() -> None:
    Order.number.add("x")  # R1 str
    Order.paid.add(True)  # R2 bool
    Order.status.add(Status.OPEN)  # R3 Enum
    Order.rank.add(Rank.LOW)  # R4 IntEnum
    Order.code.add(Code.A)  # R5 StrEnum
    Order.discount.add(1)  # R6 nullable int
    Order.id.add(UUID(int=1))  # R7 uuid7 key
    Order.user_id.add(UUID(int=1))  # R8 Id fk
    Order.total.add(Money(amount=Decimal(1)))  # R9 a whole embedded value
    Order.price.add(1)  # R10 int delta on a Decimal column
    Order.quantity.add(1.5)  # R11 float delta on an int column
