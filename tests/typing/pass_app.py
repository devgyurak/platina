"""``App``: what it takes and what a run gives (#21, design 4.1, 4.5)."""

from collections.abc import Sequence
from typing import assert_type

from platina import (
    REPEATABLE_READ,
    App,
    Changes,
    Col,
    ConsistencyToken,
    Entity,
    Id,
    Pool,
    Retry,
    RunResult,
    SealedRegistry,
    TxDefaults,
    pk,
    usecase,
)


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()


class Tick(Entity, table="ticks"):
    id: Col[int] = pk(generated="identity")


@usecase
def keep(order: Order) -> Changes:
    return Changes()


app = App(
    dsn="postgresql://app@primary/shop",
    modules=["shop.billing", "shop.catalog"],
    pool=Pool(min_size=2, max_size=20),
    defaults=TxDefaults(isolation=REPEATABLE_READ, retry=Retry(max_attempts=4), timeout="5s"),
)
assert_type(app.seal(), SealedRegistry)


async def runs(order: Order) -> None:
    result = await app.run(keep.bind(order=order), timeout="2s")
    assert_type(result, RunResult)
    assert_type(result.run_id, str)
    assert_type(result.already_done, bool)
    assert_type(result.value, object)
    assert_type(result.created(Tick), Sequence[int])
    assert_type(await app.run(keep.bind(order=order), idempotency_key="request-1"), RunResult)
    assert_type(result.token, ConsistencyToken)
    async with app as opened:
        assert_type(opened, App)


def runs_sync(order: Order) -> None:
    with app as opened:
        assert_type(opened.run_sync(keep.bind(order=order)), RunResult)
