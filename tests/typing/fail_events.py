"""Misuse of events is a type error under pyright and mypy (#9 part B2).

The codes are ``@value``'s (``fail_fields.py``) for the same misuse, confirmed against ``src/``
under both checkers. A bare ``@event`` (no parentheses) is a ``TypeError`` at runtime
(``tests/unit/core/model/test_event.py``).
"""

from datetime import datetime
from decimal import Decimal

from platina import Col, Entity, Id, column, event, pk, server_now, value


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str] = column(default="KRW")


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()


@event(aggregate=lambda: OrderPaid.order_id)
class OrderPaid:
    order_id: Col[Id[Order]]
    total: Col[Money]


def misuse(oid: Id[Order], ev: OrderPaid, other: OrderPaid) -> None:
    # fmt: off
    OrderPaid(order_id=oid)  # expect-error[reportCallIssue, call-arg]: total is required
    OrderPaid(oid, Money(amount=Decimal(1)))  # expect-error[reportCallIssue, call-arg]: the constructor is keyword-only
    ev.order_id = oid  # expect-error[reportAttributeAccessIssue, misc, arg-type]: an event is immutable
    assert ev < other  # expect-error[reportOperatorIssue, operator]: events are not ordered
    OrderPaid(order_id=oid, total=Money(amount=Decimal(1)), at=1)  # expect-error[reportCallIssue, call-arg]: at is not a field
    # fmt: on


@event(aggregate=lambda: Specified.order_id)
class Specified:  # rejected when decorated; the checkers see the specifiers (pass_events.py)
    order_id: Col[Id[Order]]
    note: Col[str] = column()
    stamp: Col[datetime] = column(server_default=server_now())


def specified(oid: Id[Order], at: datetime) -> None:
    # fmt: off
    Specified(order_id=oid)  # expect-error[reportCallIssue, call-arg]: column() without a default is required
    Specified(order_id=oid, note="n", stamp=at)  # expect-error[reportCallIssue, call-arg]: a server default is not a parameter
    # fmt: on


# fmt: off
@event()  # expect-error[reportCallIssue, reportUntypedClassDecorator, call-arg]: aggregate= is required (pyright then ignores the failed decorator)
class NoAggregate:
    amount: Col[Decimal]
# fmt: on
