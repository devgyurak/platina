"""The test kit's assertions keep the entity they are about (#27, design 4.12)."""

from datetime import UTC, datetime
from typing import assert_type

from platina import App, Changes, Col, Entity, Id, StepResult, embedded, pk, value
from platina.core.changes.types import Op
from platina.testing import Add, TestApp, Updated, compiled, contents
from platina.testing.strategies import operations, snapshots


@value
class Money:
    amount: Col[int]


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    count: Col[int]
    balance: Col[Money] = embedded(prefix="balance_")


def assertions(r: StepResult, wallet: Wallet) -> None:
    assert_type(r.updated(wallet), Updated[Wallet])
    assert_type(r.updated(wallet)[Wallet.count], object)
    assert_type(r.updated(wallet)[Wallet.balance.path(Money.amount)] == Add(1), bool)
    assert_type(Wallet.count in r.updated(wallet), bool)
    assert_type(r.inserted(Wallet), list[Wallet])
    assert_type(r.removed(wallet), bool)
    assert_type(contents(wallet), dict[str, object])


async def an_app(app: App, dsn: str, r: Changes) -> None:
    test = TestApp(app, dsn)
    with test.freeze_now(datetime(2026, 12, 1, tzinfo=UTC)), test.expect_roundtrips(max=2) as sent:
        assert_type(sent, list[tuple[str, ...]])
    assert_type(compiled(app, Wallet.where(Wallet.count > 1)).sql, str)


def drawn(wallet: Wallet) -> None:
    assert_type(snapshots(Wallet).example(), Wallet)
    assert_type(operations(Wallet).example(), list[Op[Wallet]])
