"""Projections declared for one test (#23, ADR-0018)."""

import types
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, cast

from platina import Id
from platina.app.registry import SealedRegistry
from platina.core.changes.types import Op, build_op
from platina.core.engine.projections import read_model_rows
from platina.core.expr.refs import ColumnRef
from platina.core.model.projections import Projection
from platina.core.model.registry import collect
from platina.core.model.seal import seal_entities
from platina.core.model.seal_projections import seal_projections
from platina.core.plan.projections import ProjectionRecord, SealedProjections
from platina.core.planner.upserts import ReadModelRow, UpsertRows, plan_upserts
from platina.core.schema.entities import EntityInfo, EventInfo
from tests.market.events import OrderPaid
from tests.market.models import Money, Order, User
from tests.support.commits import key
from tests.support.event_log import NOW
from tests.support.seal import build_module, indented

PROJECTIONS: Final = "shop.projections"

_SOURCE: Final = """
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

from platina import (
    Check, Col, Entity, Id, column, embedded, event, fk, invariant, pk, projection, server_now,
    value, version_column,
)


class Status(Enum):
    OPEN = "open"
    DONE = "done"


@value
class Money:
    amount: Col[Decimal]
    currency: Col[str]


@value
class Size:
    amount: Col[Decimal]
    unit: Col[str]{sized}


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    version: Col[int] = version_column()


@event(aggregate=lambda: Paid.order_id)
class Paid:
    order_id: Col[Id[Order]]
    user_id: Col[Id[User]]
    maybe_id: Col[Id[User] | None]
    count: Col[int]
    day: Col[date]


@event(aggregate=lambda: Priced.order_id)
class Priced:
    order_id: Col[Id[Order]]
    size: Col[Size]


class Spending(Entity, table="spending"{options}):
    {key_line}
{columns}


@projection(on={on}, into={into}, key={key}{given})
def spending({parameters}):
    return ()
{after}
"""


SIZED: Final = ("", " = column(length=5)", ' = column(default="kg")')
"""What ``projection_module`` can give the column ``Size.unit``."""


def projection_module(
    *columns: str,
    key_line: str = 'user_id: Col[Id[User]] = pk(generated="projection")',
    options: str = "",
    on: str = "Paid",
    into: str = "Spending",
    key: str = "Paid.user_id",
    given: str = "",
    parameters: str = "event",
    after: str = "",
    sized: str = "",
) -> types.ModuleType:
    """An event ``Paid``, the read model ``Spending`` with ``columns`` and a projection."""
    source = _SOURCE.format(
        options=options,
        key_line=key_line,
        columns=indented(columns or ("count: Col[int]",)),
        on=on,
        into=into,
        key=key,
        given=given,
        parameters=parameters,
        after=after,
        sized=sized,
    )
    return build_module(source, name=PROJECTIONS)


def sealed(module: types.ModuleType) -> SealedProjections:
    registry = collect([module])
    return seal_projections(registry, seal_entities(registry))


def sealed_event(module: types.ModuleType, cls: type[object]) -> EventInfo:
    (found,) = [one for one in seal_entities(collect([module])).events if one.cls is cls]
    return found


def keys_as(module: types.ModuleType, declared: str, *values: object) -> list[object]:
    """``values`` as keys of the declared type: members, for the enum of ``module``."""
    return [module.Status(value) for value in values] if declared == "Status" else [*values]


def rows_of(target: EntityInfo, keys: Sequence[object]) -> tuple[object, ...]:
    """The keys of the rows that one statement writes for ``keys``, in its order."""
    (statement,) = plan_upserts([ReadModelRow(target, (), key, (), ()) for key in keys])
    return tuple(row[0] for row in statement.rows)


def rows_of_two_models(*, count: int) -> list[tuple[str, tuple[tuple[object, ...], ...]]]:
    """The table and the rows of each statement, for one event with two read models of one key."""
    module = projection_module(
        after=(
            "class Count(Entity, table='counts'):\n"
            "    user_id: Col[Id[User]] = pk(generated='projection')\n    hits: Col[int]\n"
            "class Total(Entity, table='totals'):\n"
            "    user_id: Col[Id[User]] = pk(generated='projection')\n    total: Col[int]\n"
            "@projection(on=Paid, into=Count, key=Paid.user_id)\n"
            "def counts(e):\n    return (Count.hits.add(1),)\n"
            "@projection(on=Paid, into=Total, key=Paid.user_id)\n"
            "def totals(e):\n    return (Total.total.add(e.count),)\n"
        )
    )
    made: Any = module.Paid
    event = made(
        order_id=key(2), user_id=key(1), maybe_id=None, count=count, day=date(2026, 12, 25)
    )
    found = plan_upserts(read_model_rows([event], sealed(module).inline))
    return [(one.entity.table, one.rows) for one in found]


def keys_after(record: ProjectionRecord, *events: object) -> tuple[object, ...]:
    """The keys of the rows that ``record`` writes for ``events``, each of which is its key."""

    def add(_: object) -> tuple[Op[Any], ...]:
        return (build_op(ColumnRef(record.target.cls, "count", None), "add", 1),)

    adding = replace(record, invoke=add)
    rows = read_model_rows(events, {type(events[0]): (adding,)})
    return tuple(one.key for one in rows)


def the_record(module: types.ModuleType) -> ProjectionRecord:
    found = sealed(module)
    (record,) = (*(one for records in found.inline.values() for one in records), *found.consumed)
    return record


def starting(record: ProjectionRecord) -> dict[str, object]:
    """What a new row holds before its first event, by column."""
    return {column.name: value for column, value in record.starts}


def upserts(market: SealedRegistry, *events: object) -> tuple[UpsertRows, ...]:
    """What the projections of ``tests/market`` write for ``events``."""
    return plan_upserts(read_model_rows(events, market.projections.inline))


def ops_of(projection: Projection[Any, Any], event: object) -> list[tuple[str, str, object]]:
    return [(op.ref.name, op.kind, op.value) for op in projection(event)]


def written(statement: UpsertRows) -> list[tuple[str, str]]:
    return [(column.name, kind) for column, kind in statement.columns]


def returning(returned: object, *, of: Any) -> Projection[Any, Any]:
    """A copy of the projection ``of`` whose body returns ``returned``."""
    body: Any = lambda _: returned  # noqa: E731 - it has no type of a projection's body
    into, key = of.__platina_into__, of.__platina_key__
    return Projection(body, of.__platina_event__, into, key, "inline", None)


def paid(order: int, user: int, amount: int, at: datetime = NOW) -> OrderPaid:
    return OrderPaid(
        order_id=cast(Id[Order], key(order)),
        user_id=cast(Id[User], key(user)),
        total=Money(amount=Decimal(amount), currency="KRW"),
        paid_at=at,
    )
