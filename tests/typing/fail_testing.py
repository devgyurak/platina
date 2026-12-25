"""Asking about a column of another entity is a type error (#27)."""

from platina import Col, Entity, Id, StepResult, pk
from platina.testing import TestApp


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    count: Col[int]


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    number: Col[int]


def misuse(r: StepResult, wallet: Wallet, app: TestApp) -> None:
    r.updated(wallet)[Order.number]  # expect-error[reportArgumentType, index]
    _ = Order.number in r.updated(wallet)  # expect-error[reportOperatorIssue, operator]
    r.updated(wallet)["count"]  # expect-error[reportArgumentType, index]
    r.inserted(wallet)  # expect-error[reportArgumentType, arg-type]
    app.expect_roundtrips(2)  # expect-error[reportCallIssue, call-arg]
