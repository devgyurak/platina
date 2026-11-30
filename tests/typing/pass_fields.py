"""The field descriptors and ``@value`` infer as designed under pyright and mypy (#9 part B1).

Class access is ``Column[Owner, T]``, instance access ``T`` (design 8.2, ADR-0004); a value is
ordered and hashable; ``Column`` is covariant in its owner; ``Id[E]`` is a ``UUID``.
"""

from decimal import Decimal
from typing import assert_type
from uuid import UUID

from platina import Col, Column, Id, column, value


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


@value
class Code:
    text: Col[str] = column(length=3)


class Order: ...


m = Money(amount=Decimal(1))
m1 = Money(amount=Decimal(1))
m2 = Money(amount=Decimal(2), currency="USD")
code = Code(text="abc")  # column(length=3) gives no default: text is a required parameter

assert_type(Money.amount, Column[Money, Decimal])
assert_type(Money.currency, Column[Money, str])
assert_type(m.amount, Decimal)
assert_type(m.currency, str)  # the default was omitted
assert_type(m1 < m2, bool)
assert_type({m}, set[Money])


def owner_covariant(amount: Column[Money, Decimal]) -> Column[object, Decimal]:
    return amount


def id_is_a_uuid(some_id: Id[Order]) -> UUID:
    u: UUID = some_id
    return u
