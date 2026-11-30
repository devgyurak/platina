"""Declarations for the ``@event`` tests of #9 part B2.

The well-formed events live at module level so every test shares them read-only; an event needs
no ID source, so its instances may be module-level parametrize values too. The ``declare_*``
functions each build one malformed class (a class statement inside ``pytest.raises`` is a
compound statement, ruff PT012); what a type checker or ruff would flag here is source text in a
``FreshModule``.

This module must not use ``from __future__ import annotations``: ``@event`` rejects string
annotations (``tests/support/string_declarations.py`` is the module that has that import).
"""

from collections.abc import Callable
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from platina import Col, Id, event
from tests.support.fields import FreshModule, Money
from tests.support.fields import Order as OrderTarget

ORDER_KEY = UUID("01890000-0000-7000-8000-000000000001")
OTHER_ORDER_KEY = UUID("01890000-0000-7000-8000-000000000002")


@event(aggregate=lambda: OrderPaid.order_id)
class OrderPaid:
    order_id: Col[Id[OrderTarget]]
    total: Col[Money]


@event(aggregate=lambda: OrderRefunded.order_id)
class OrderRefunded:
    """The same fields as ``OrderPaid`` in another event: equality is per class."""

    order_id: Col[Id[OrderTarget]]
    total: Col[Money]


def paid(*, key: UUID = ORDER_KEY, amount: Decimal = Decimal(1)) -> OrderPaid:
    return OrderPaid(order_id=cast(Id[OrderTarget], key), total=Money(amount=amount))


def refunded(*, key: UUID = ORDER_KEY, amount: Decimal = Decimal(1)) -> OrderRefunded:
    return OrderRefunded(order_id=cast(Id[OrderTarget], key), total=Money(amount=amount))


def declare_event_with_failing_aggregate() -> type[object]:
    """``@event(aggregate=...)`` whose lambda raises ``NameError`` if it is ever called."""

    @event(aggregate=lambda: Missing.order_id)  # type: ignore[name-defined]  # noqa: F821 - never evaluated
    class Shipped:
        order_id: Col[Id[OrderTarget]]

    return Shipped


# --------------------------------------------------------------------------- fresh modules

_EVENT_SOURCE = """
import typing
from decimal import Decimal
from typing import ClassVar, Optional

from platina import Col, Id, column, event
{prelude}

@event(aggregate=lambda: {name}.amount)
class {name}{bases}:
{body}
"""


def declare_event(name: str, *body: str, bases: str = "", prelude: str = "") -> FreshModule:
    """A fresh module with ``@event(...) class <name><bases>:`` and one body line per item."""
    lines = "\n".join(f"    {line}" for line in body)
    return FreshModule(_EVENT_SOURCE.format(name=name, bases=bases, prelude=prelude, body=lines))


def declare_event_class(name: str, *body: str, **options: Any) -> type[object]:
    return declare_event(name, *body, **options).get(name)


def declare_event_with_field(line: str) -> type[object]:
    """``@event class Fielded`` whose one field is the body ``line``."""
    return declare_event_class("Fielded", line)


def declare_event_subclass() -> type[object]:
    """``@event`` on a subclass of an event."""
    prelude = """

@event(aggregate=lambda: Base.amount)
class Base:
    amount: Col[Decimal]
"""
    return declare_event_class("Sub", "pass", bases="(Base)", prelude=prelude)


_PLAIN_SUBCLASS_SOURCE = """
from decimal import Decimal

from platina import Col, event


@event(aggregate=lambda: Base.amount)
class Base:
    amount: Col[Decimal]


class Sub(Base):
    pass
"""


def declare_plain_subclass_of_event() -> type[object]:
    """A subclass of an event that is not decorated."""
    return FreshModule(_PLAIN_SUBCLASS_SOURCE).get("Sub")


_GENERATED_MEMBERS = {
    "__init__": "def __init__(self) -> None: ...",
    "__eq__": "def __eq__(self, other: object) -> bool: return True",
    "__hash__": "def __hash__(self) -> int: return 0",
    "__setattr__": "def __setattr__(self, name: str, value: object) -> None: ...",
    "__delattr__": "def __delattr__(self, name: str) -> None: ...",
    "__slots__": "__slots__ = ()",
}


def declare_event_defining(member: str) -> type[object]:
    """``@event class Defining`` whose body also defines ``member``, which ``@event`` generates."""
    return declare_event_class("Defining", "amount: Col[Decimal]", _GENERATED_MEMBERS[member])


def declare_event_with_post_init() -> type[object]:
    return declare_event_class(
        "Checked", "amount: Col[Decimal]", "def __post_init__(self) -> None: ..."
    )


def declare_event_inheriting_post_init() -> type[object]:
    prelude = """

class Checking:
    def __post_init__(self) -> None: ...
"""
    return declare_event_class(
        "Checked", "amount: Col[Decimal]", bases="(Checking)", prelude=prelude
    )


def declare_event_inheriting_field() -> type[object]:
    """``@event class Sub(Base)`` where the plain class ``Base`` declares a field."""
    prelude = """

class Base:
    amount: Col[Decimal] = column()
"""
    return declare_event_class("Sub", "other: Col[Decimal]", bases="(Base)", prelude=prelude)


_TWICE_SOURCE = """
from decimal import Decimal

from platina import Col, event


@event(aggregate=lambda: Twice.amount)
@event(aggregate=lambda: Twice.amount)
class Twice:
    amount: Col[Decimal]
"""


def declare_event_decorated_twice() -> type[object]:
    return FreshModule(_TWICE_SOURCE).get("Twice")


_BARE_SOURCE = """
from decimal import Decimal

from platina import Col, event


@event
class Bare:
    amount: Col[Decimal]
"""


def declare_bare_event() -> type[object]:
    """``@event`` without parentheses (and so without ``aggregate=``)."""
    return FreshModule(_BARE_SOURCE).get("Bare")


def aggregate_of(cls: type[object]) -> Callable[[], object]:
    """The ``aggregate=`` callable ``@event`` stored on ``cls``, not called."""
    aggregate: Callable[[], object] = cls.__dict__["__platina_aggregate__"]
    return aggregate
