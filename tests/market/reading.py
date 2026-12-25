"""The queries of the market: one of each form (#24)."""

from decimal import Decimal

from platina import Id, Query, Repository, Select, count, dto, query, raw, select
from tests.market.models import Item, Money, Order, OrderStatus, User


@dto
class OrderSummary:
    id: Id[Order]
    status: OrderStatus
    total: Decimal
    user_id: Id[User] | None
    item_count: int


@dto
class OrderLine:
    order_id: Id[Order]
    variant: str | None
    first_name: str | None


@dto
class VariantSales:
    variant: str
    quantity: Decimal | None


class OrderQueries(Repository[Order]):
    @query
    def summaries(self, *, limit: int = 20) -> Select[OrderSummary]:
        return (
            select(
                OrderSummary,
                id=Order.id,
                status=Order.status,
                total=Order.total.path(Money.amount),
                user_id=Order.user_id,
                item_count=count(Item.id),
            )
            .join(Order.items, outer=True)
            .group_by(Order.id)
            .order_by(Order.id.desc())
            .limit(limit)
        )

    @query
    def lines(self, order: Id[Order]) -> Select[OrderLine]:
        return (
            select(OrderLine, order_id=Order.id, variant=Item.variant, first_name=User.first_name)
            .join(Order.items)
            .join(Order.user, outer=True)
            .where(Order.id == order, Item.quantity >= 1)
            .order_by(Item.position)
        )

    @query
    def sold(self, variants: list[str], at_least: int) -> Query[VariantSales]:
        return raw(
            VariantSales,
            t"""
            SELECT variant, sum(quantity) AS quantity
            FROM items
            WHERE variant = ANY({variants}) AND variant NOT LIKE 'x%'
            GROUP BY variant
            HAVING sum(quantity) >= {at_least}
            ORDER BY variant
            """,
        )


order_queries = OrderQueries()
