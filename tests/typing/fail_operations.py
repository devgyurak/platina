"""Misuse of column operations and of the operand marker is a type error under pyright and mypy
(#9 part C1).

The codes are the ones spike 0011 observed (``docs/spikes/0011-operand-marker-and-add.md``:
``.add()`` shape A, marker variant V1); the real ``src/`` gives the same ones.
``.add()`` on a type that no overload accepts is an attribute error in pyright (strict adds the
unknown member type) and ``misc`` in mypy, which adds ``call-overload`` where the delta matches
no overload's parameter either.
"""

from decimal import Decimal
from enum import Enum, IntEnum, StrEnum
from typing import Any, NewType
from uuid import UUID

from platina import Col, Column, Entity, Id, column, embedded, fk, pk, value
from platina.core.changes.types import Op
from platina.core.expr.operand import Expr
from platina.core.expr.pred import Pred
from platina.core.expr.refs import ColumnRef


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


@value
class Rate:
    amount: Col[Decimal]


class Status(Enum):
    OPEN = "open"


class Rank(IntEnum):
    LOW = 1


class Code(StrEnum):
    A = "a"


UserNo = NewType("UserNo", int)


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk(generated="uuid7")
    number: Col[str] = column()
    paid: Col[bool] = column()
    status: Col[Status] = column()
    rank: Col[Rank] = column()
    code: Col[Code] = column()
    discount: Col[int | None] = column()
    quantity: Col[int] = column()
    price: Col[Decimal] = column()
    total: Col[Money] = embedded(prefix="total_")
    user_id: Col[Id[User]] = fk(lambda: User)
    user_no: Col[UserNo] = column()


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    balance: Col[Money] = embedded(prefix="balance_")


def misuse(order: Order) -> None:
    money = Money(amount=Decimal(1))
    # fmt: off
    Order.number.add("x")  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc, call-overload]: a str is not a number (spike 0011 R1)
    Order.paid.add(True)  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: a bool is not a number (spike 0011 R2)
    Order.status.add(Status.OPEN)  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc, call-overload]: an Enum is not a number (spike 0011 R3)
    Order.rank.add(Rank.LOW)  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: an IntEnum is not a number (spike 0011 R4)
    Order.code.add(Code.A)  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc, call-overload]: a StrEnum is not a number (spike 0011 R5)
    Order.discount.add(1)  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: NULL + n is NULL (decision 4g, spike 0011 R6)
    Order.id.add(UUID(int=1))  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc, call-overload]: a uuid7 key is not a number (spike 0011 R7)
    Order.user_id.add(UUID(int=1))  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc, call-overload]: an Id fk is not a number (spike 0011 R8)
    Order.total.add(money)  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc, call-overload]: a whole embedded value is not a number (spike 0011 R9)
    Order.user_no.add(1)  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, misc]: a NewType of int is not exactly int (design 8.2)
    Order.price.add(1)  # expect-error[reportArgumentType, arg-type]: a Decimal column takes a Decimal delta (spike 0011 R10)
    Order.quantity.add(1.5)  # expect-error[reportArgumentType, arg-type]: an int column takes an int delta (spike 0011 R11)
    Order.quantity.add(Order.quantity)  # expect-error[reportArgumentType, arg-type]: a delta is a value, not a column
    Order.price.add(1.5)  # expect-error[reportArgumentType, arg-type]: a Decimal column takes a Decimal delta, not a float
    Order.total.path(Rate.amount)  # expect-error[reportArgumentType, arg-type]: a path step is a field of the value class, not of another @value
    Order.total.path(Wallet.balance)  # expect-error[reportArgumentType, arg-type]: a path step is a field of the value class, not of an entity
    Order.number.path(Money.amount)  # expect-error[reportArgumentType, arg-type]: a str column has no Money fields
    Order.total.path(Money.amount).path(Money.amount)  # expect-error[reportArgumentType, arg-type]: a Decimal has no Money fields
    Order.status.to(123)  # expect-error[reportArgumentType, arg-type]: an int is not a Status
    Order.number.to(Order.user_id)  # expect-error[reportArgumentType, arg-type]: a column is not a str value
    order.set(Wallet.balance.to(money))  # expect-error[reportArgumentType, arg-type]: a Wallet operation is not an Order operation
    order.set(Wallet.balance.path(Money.amount).add(Decimal(1)))  # expect-error[reportArgumentType, arg-type]: a path keeps its root owner, Wallet
    # fmt: on


def construct_op(ref: ColumnRef) -> None:
    # fmt: off
    Op()  # expect-error[reportCallIssue, call-arg]: Op has no public constructor
    Op(ref)  # expect-error[reportArgumentType, arg-type]: the one parameter is Never, so no argument fits
    Op(ref, "to", 1)  # expect-error[reportCallIssue, arg-type, call-arg]: Op has no public constructor
    # fmt: on


def narrow(e: Expr[object]) -> Expr[Order]:
    return e  # expect-error[reportReturnType, return-value]: Expr is covariant, not contravariant


def as_column(e: Expr[Order]) -> Column[Order, Any]:
    return e  # expect-error[reportReturnType, return-value]: the marker does not narrow to Column


def as_pred(e: Expr[Order]) -> Pred[Order]:
    return e  # expect-error[reportReturnType, return-value]: the marker does not narrow to Pred


def column_default() -> None:
    # fmt: off
    column(server_default=Order.number)  # expect-error[reportArgumentType, call-overload]: a server default is a Node, not a column
    # fmt: on
