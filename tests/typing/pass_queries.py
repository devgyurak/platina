"""The query path: the class of the rows reaches the caller (#24, design 4.3, 4.6, 4.9)."""

from collections.abc import Callable
from decimal import Decimal
from typing import assert_type

from platina import (
    App,
    Col,
    Entity,
    Id,
    Owned,
    Query,
    Reader,
    Repository,
    Select,
    SyncReader,
    count,
    dto,
    owns_many,
    parent_fk,
    pk,
    query,
    raw,
    select,
)


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    total: Col[Decimal]
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    quantity: Col[int]


@dto
class Summary:
    id: Id[Order]
    total: Decimal
    items: int


class OrderRepo(Repository[Order]):
    @query
    def summaries(self, least: Decimal, *, limit: int = 20) -> Select[Summary]:
        return (
            select(Summary, id=Order.id, total=Order.total, items=count(Item.id))
            .join(Order.items, outer=True)
            .where(Order.total >= least, Item.quantity > 1)
            .group_by(Order.id)
            .order_by(Order.total.desc(), Order.id)
            .limit(limit)
        )

    @query
    def largest(self, least: Decimal) -> Query[Summary]:
        return raw(
            Summary, t"SELECT id, total, 0::bigint AS items FROM orders WHERE total > {least}"
        )


orders = OrderRepo()
assert_type(orders.summaries(Decimal(1), limit=2), Select[Summary])
assert_type(orders.largest(Decimal(1)), Query[Summary])
factory: Callable[[Decimal], Query[Summary]] = orders.largest


async def reads(app: App) -> None:
    rows = await app.query(orders.summaries(Decimal(1)))
    assert_type(rows, list[Summary])
    assert_type(rows[0].total, Decimal)
    assert_type(await app.query(orders.largest(Decimal(1)), timeout="2s"), list[Summary])
    async with app.read(consistency="snapshot") as reader:
        assert_type(reader, Reader)
        assert_type(await reader.query(orders.summaries(Decimal(1))), list[Summary])


def reads_sync(app: App) -> None:
    assert_type(app.query_sync(orders.largest(Decimal(1))), list[Summary])
    with app.read_sync(consistency="serializable", timeout="2s") as reader:
        assert_type(reader, SyncReader)
        assert_type(reader.query(orders.largest(Decimal(1))), list[Summary])
