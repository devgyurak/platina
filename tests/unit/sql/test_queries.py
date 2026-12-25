"""The SQL of ``select(...)`` and ``raw(...)`` (#24, design 4.3, 4.9)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum

import pytest

from platina import Id, dto, raw, select
from platina.core.engine.dialect import CompiledSQL
from tests.market.models import Item, Money, Order, OrderStatus, User
from tests.support.commits import key
from tests.support.queries import compiled

MOMENT = datetime(2026, 12, 25, tzinfo=UTC)


class Tone(StrEnum):
    SOFT = "soft"


@dto
class Key:
    id: Id[Order]


KEY = select(Key, id=Order.id)
FROM = 'SELECT t0."id" AS "id" FROM "orders" AS t0'


@pytest.mark.parametrize(
    ("query", "sql", "params"),
    [
        (KEY, f"{FROM} WHERE TRUE", ()),
        (
            KEY.where(Order.status == OrderStatus.PAID).limit(3).where(Order.user_id.is_null()),
            f'{FROM} WHERE t0."status" = %s::text AND t0."user_id" IS NULL LIMIT %s::bigint',
            ("paid", 3),
        ),
        (
            KEY.join(Order.items).where(
                Item.quantity > 1, Order.total.path(Money.amount) == Item.price.path(Money.amount)
            ),
            f'{FROM} JOIN "items" AS t1 ON t1."order_id" = t0."id" '
            'WHERE t1."quantity" > %s::bigint AND t0."total_amount" = t1."price_amount"',
            (1,),
        ),
        (
            KEY.join(Order.user, outer=True).join(User.addresses),
            f'{FROM} LEFT JOIN "users" AS t1 ON t1."id" = t0."user_id" '
            'JOIN "addresses" AS t2 ON t2."user_id" = t1."id" WHERE TRUE',
            (),
        ),
        (
            KEY.group_by(Order.id).order_by(Order.id).order_by(Order.status.desc()),
            f'{FROM} WHERE TRUE GROUP BY t0."id" ORDER BY t0."id", t0."status" DESC',
            (),
        ),
    ],
)
def test_a_select(query, sql, params):
    # when / then
    assert compiled(query) == CompiledSQL(sql, params)


@pytest.mark.parametrize(
    ("value", "cast", "param"),
    [
        (1, "::bigint", 1),
        (True, "::boolean", True),
        (0.5, "::double precision", 0.5),
        (Decimal("1.5"), "::numeric", Decimal("1.5")),
        ("a", "::text", "a"),
        (Tone.SOFT, "::text", "soft"),
        (OrderStatus.PAID, "::text", "paid"),
        (key(1), "::uuid", key(1)),
        (date(2026, 12, 25), "::date", date(2026, 12, 25)),
        (MOMENT, "::timestamptz", MOMENT),
        ([OrderStatus.PAID], "::text[]", ["paid"]),
        ((1, 2), "::bigint[]", [1, 2]),
        ([], "", []),
        (None, "", None),
    ],
)
def test_a_value_of_raw_sql_is_cast_by_its_class(value, cast, param):
    # when / then
    assert compiled(raw(Key, t"SELECT {value} % 2 AS id")) == CompiledSQL(
        f"SELECT %s{cast} %% 2 AS id", (param,)
    )
