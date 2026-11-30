"""Misuse of entities is a type error under pyright and mypy (#9 part B2).

The codes are the ones spikes 0001, 0007 and 0010 observed (``docs/spikes/0010-entity-base-shapes.md``
variant A for the class keywords and the reserved names), confirmed against ``src/`` under both
checkers. The three ``Order(...)`` calls that each leave out one field pin ``column``,
``embedded`` and ``fk`` as field specifiers of ``Entity``'s ``dataclass_transform``.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from platina import (
    Col,
    Entity,
    Id,
    column,
    embedded,
    fk,
    parent_fk,
    pk,
    server_now,
    value,
    version_column,
)
from platina.core.changes.types import Op, RelOp, RowSet
from platina.core.expr.pred import Pred


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()
    name: Col[str] = column()


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    balance: Col[Decimal] = column()


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk(generated="uuid7")
    number: Col[str] = column(unique=True, length=20)
    total: Col[Money] = embedded(prefix="total_")
    user_id: Col[Id[User]] = fk(lambda: User)
    version: Col[int] = version_column()
    created_at: Col[datetime] = column(server_default=server_now())


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    sku: Col[str] = column(length=40)
    position: Col[int] = column()


class Base: ...


class Sub(Base): ...


def misuse(
    order: Order,
    uid: Id[User],
    oid: Id[Order],
    iid: Id[Item],
    u: UUID,
    wallet_op: Op[Wallet],
    wallet_pred: Pred[Wallet],
) -> object:
    money = Money(amount=Decimal(1))
    # fmt: off
    order.number = "x"  # expect-error[reportAttributeAccessIssue, misc, arg-type]: an entity is immutable (ADR-0003, P-C)
    Order(total=money, user_id=uid)  # expect-error[reportCallIssue, call-arg]: number (a column) is required
    Order(number="A-1", user_id=uid)  # expect-error[reportCallIssue, call-arg]: total (embedded) is required
    Order(number="A-1", total=money)  # expect-error[reportCallIssue, call-arg]: user_id (an fk) is required
    Order(id=oid, number="A-1", total=money, user_id=uid)  # expect-error[reportCallIssue, call-arg]: a generated key is not a parameter
    Order(version=1, number="A-1", total=money, user_id=uid)  # expect-error[reportCallIssue, call-arg]: version_column() is not a parameter
    Order(created_at=datetime(2026, 1, 1), number="A-1", total=money, user_id=uid)  # expect-error[reportCallIssue, call-arg]: a server default is not a parameter
    Item(order_id=oid, sku="S", position=1)  # expect-error[reportCallIssue, call-arg]: the parent key of an owned child is not a parameter (spike 0006)
    Order("A-1", money, uid)  # expect-error[reportCallIssue, call-arg]: the constructor is keyword-only
    rows = Order.where()  # expect-error[reportCallIssue, reportUnknownVariableType, call-arg]: where takes a predicate
    order.extra = 1  # expect-error[reportAttributeAccessIssue, attr-defined]: an entity has no other attributes (spike 0010 E)
    assert order.numbr  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, attr-defined]: an undeclared attribute is not read (pyright strict adds the unknown member type)
    assert order < order  # expect-error[reportOperatorIssue, operator]: entities are not ordered
    Entity()  # expect-error[reportCallIssue, call-arg]: Entity itself is not built
    order.set(wallet_op)  # expect-error[reportArgumentType, arg-type]: a Wallet operation is not an Order operation
    Order.where(wallet_pred)  # expect-error[reportArgumentType, arg-type]: a Wallet predicate is not an Order predicate
    order.set(unsafe_bypass="reason")  # expect-error[reportCallIssue, call-arg]: unsafe_bypass belongs to a set change (design 8.2), not to Entity.set
    # fmt: on
    del rows  # not returned: its unknown type would add an error on the return line
    return (iid, u)


def variance(
    op_base: Op[Base],
    relop_base: RelOp[Base],
    relop_sub: RelOp[Sub],
    rows_base: RowSet[Base],
    rows_sub: RowSet[Sub],
    pred_base: Pred[Base],
) -> tuple[object, ...]:
    # fmt: off
    a: Op[Sub] = op_base  # expect-error[reportAssignmentType, assignment]: Op is not contravariant
    b: RelOp[Base] = relop_sub  # expect-error[reportAssignmentType, assignment]: RelOp is invariant, not covariant
    c: RelOp[Sub] = relop_base  # expect-error[reportAssignmentType, assignment]: RelOp is invariant, not contravariant
    d: RowSet[Base] = rows_sub  # expect-error[reportAssignmentType, assignment]: RowSet is invariant, not covariant
    e: RowSet[Sub] = rows_base  # expect-error[reportAssignmentType, assignment]: RowSet is invariant, not contravariant
    f: Pred[Sub] = pred_base  # expect-error[reportAssignmentType, assignment]: Pred is not contravariant
    # fmt: on
    return (a, b, c, d, e, f)


# fmt: off
class NoTable(Entity):  # expect-error[reportCallIssue, reportGeneralTypeIssues, call-arg]: table= is required (spike 0010 A)
    id: Col[Id[NoTable]] = pk()


class KwOnly(Entity, table="kw_only", kw_only=True):  # expect-error[reportGeneralTypeIssues, reportCallIssue, call-arg]: kw_only is not an Entity keyword
    id: Col[Id[KwOnly]] = pk()


class BadRoot(Entity, table="bad_root", aggregate_root=1):  # expect-error[reportGeneralTypeIssues, reportArgumentType, arg-type]: aggregate_root is a bool
    id: Col[Id[BadRoot]] = pk()


class BadTable(Entity, table=1):  # expect-error[reportGeneralTypeIssues, reportArgumentType, arg-type]: table is a str (spike 0010 A)
    id: Col[Id[BadTable]] = pk()


class ReservedSet(Entity, table="r_set"):
    id: Col[Id[ReservedSet]] = pk()
    set: Col[int] = column()  # expect-error[reportIncompatibleMethodOverride, assignment]: set is an Entity method (spike 0001 F2)


class ReservedDelete(Entity, table="r_delete"):
    id: Col[Id[ReservedDelete]] = pk()
    delete: Col[int] = column()  # expect-error[reportIncompatibleMethodOverride, assignment]: delete is an Entity method (spike 0007 F29)


class ReservedRef(Entity, table="r_ref"):
    id: Col[Id[ReservedRef]] = pk()
    ref: Col[int] = column()  # expect-error[reportIncompatibleMethodOverride, assignment]: ref is an Entity method (spike 0010 E)


class ReservedWhere(Entity, table="r_where"):
    id: Col[Id[ReservedWhere]] = pk()
    where: Col[int] = column()  # expect-error[reportIncompatibleMethodOverride, assignment]: where is an Entity method (spike 0010 E)


class ReservedStub(Entity, table="r_stub"):
    id: Col[Id[ReservedStub]] = pk()
    stub: Col[int] = column()  # expect-error[reportIncompatibleMethodOverride, assignment]: stub is an Entity method (spike 0010 E)
# fmt: on
