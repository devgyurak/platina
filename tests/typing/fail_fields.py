"""Misuse of the field descriptors and ``@value`` is a type error under pyright and mypy (#9 B1).

The codes were confirmed against ``src/``; the variance lines' codes are the ones spike 0009
observed (``variance/fail_col_declared.py``).

Not here because only one checker observes it: ``frozen`` (from ``dataclass_transform``'s
``frozen_default``) is what pyright reads for hashability (``{m}`` in ``pass_fields.py``), and
mypy accepts ``del m.amount`` - a gap recorded in design section 8.2 and caught at run time
(``UsageError``).
"""

from decimal import Decimal
from uuid import UUID

from platina import Col, Column, Id, column, value, version_column


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


@value
class Price:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


@value
class Code:
    text: Col[str] = column(length=3)


class Base: ...


class Sub(Base): ...


class User: ...


class Order: ...


m = Money(amount=Decimal(1))


def wants_order(c: Column[Order, Decimal]) -> None: ...


def misuse(
    wide: Column[Money, object],
    narrow: Column[Money, bool],
    plain: Column[Money, int],
    base: Column[object, int],
    flag: Col[bool],
    count: Col[int],
    order_id: Id[Order],
    raw: UUID,
    sub_id: Id[Sub],
    base_id: Id[Base],
) -> tuple[object, ...]:
    # fmt: off
    m.amount = Decimal(1)  # expect-error[reportAttributeAccessIssue, misc, arg-type]: a value is immutable (as spike 0001 round 2 `order.status = ...`)
    Money()  # expect-error[reportCallIssue, call-arg]: amount is required (as spike 0001 round 2 `Order(number=...)`)
    Money(amount=1)  # expect-error[reportArgumentType, arg-type]: int is not Decimal
    Money(Decimal(1))  # expect-error[reportCallIssue, call-arg]: the constructor is keyword-only
    a: Column[Money, Decimal] = wide  # expect-error[reportAssignmentType, assignment]: value not contravariant (spike 0009 variance)
    b: Column[Money, int] = narrow  # expect-error[reportAssignmentType, assignment]: value not covariant (spike 0009 variance)
    c: Column[Money, int | None] = plain  # expect-error[reportAssignmentType, assignment]: value not covariant, nullability (spike 0009 variance)
    d: Column[Money, int] = base  # expect-error[reportAssignmentType, assignment]: owner not contravariant (spike 0009 variance)
    e: Col[int] = flag  # expect-error[reportAssignmentType, assignment]: Col is invariant, not covariant
    f: Col[int | None] = count  # expect-error[reportAssignmentType, assignment]: Col is invariant, nullability
    g: Id[User] = order_id  # expect-error[reportAssignmentType, assignment]: Id[Order] is not Id[User]
    h: Id[Order] = raw  # expect-error[reportAssignmentType, assignment]: a plain UUID is not Id[Order]
    i: Id[Base] = sub_id  # expect-error[reportAssignmentType, assignment]: Id is invariant, not covariant
    j: Id[Sub] = base_id  # expect-error[reportAssignmentType, assignment]: Id is invariant, not contravariant
    Code()  # expect-error[reportCallIssue, call-arg]: a specifier without a default leaves the field required (field_specifiers)
    assert Money(amount=Decimal(1)) < Price(amount=Decimal(1))  # expect-error[reportOperatorIssue, operator]: order is per class
    Money(amount=Decimal(1), rate=1)  # expect-error[reportCallIssue, call-arg]: rate is not a field
    version_column(trigger="yes")  # expect-error[reportArgumentType, arg-type]: trigger= is a bool
    v: Col[str] = version_column()  # expect-error[reportAssignmentType, assignment]: version_column() is a Col[int]
    Money.amount = Decimal(2)  # expect-error[reportAttributeAccessIssue, assignment]: class access is a Column, not assignable
    m.extra = 1  # expect-error[reportAttributeAccessIssue, attr-defined]: a value has no other attributes
    wants_order(Money.amount)  # expect-error[reportArgumentType, arg-type]: a Money column is not an Order column
    # fmt: on
    return (a, b, c, d, e, f, g, h, i, j, v)


@value
class Bad:
    # fmt: off
    status: Col[str] = column(default=123)  # expect-error[reportAssignmentType, arg-type]: the default is not a str - pyright reports the Col[int] assignment, mypy the argument
    # fmt: on
