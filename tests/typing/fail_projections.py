"""Misuse of ``@projection`` and ``Observer`` is a type error (#23, design 11.8)."""

from decimal import Decimal

from platina import App, Col, Entity, Id, Ops, event, pk, projection, version_column


class User(Entity, table="users", aggregate_root=True):
    id: Col[Id[User]] = pk()
    version: Col[int] = version_column()


@event(aggregate=lambda: Paid.user_id)
class Paid:
    user_id: Col[Id[User]]
    amount: Col[Decimal]


@event(aggregate=lambda: Seen.user_id)
class Seen:
    user_id: Col[Id[User]]


class Spending(Entity, table="spending"):
    user_id: Col[Id[User]] = pk(generated="projection")
    total: Col[Decimal]


class Other(Entity, table="other"):
    user_id: Col[Id[User]] = pk(generated="projection")
    total: Col[Decimal]


@projection(on=Paid, into=Spending, key=Paid.user_id)
def another_table(e: Paid) -> Ops[Spending]:
    return (Other.total.add(e.amount),)  # expect-error[reportReturnType, return-value]


@projection(on=Paid, into=Spending, key=Paid.user_id)  # expect-error[reportArgumentType, arg-type]
def another_event(e: Seen) -> Ops[Spending]:
    return ()


@projection(on=Paid, into=Spending, key=Paid.user_id)  # expect-error[reportArgumentType, arg-type]
def another_target(e: Paid) -> Ops[Other]:
    return ()


@projection(on=Paid, into=Spending)  # expect-error[reportCallIssue, reportUntypedFunctionDecorator, call-arg]  # fmt: skip
def without_key(e: Paid) -> Ops[Spending]:
    return ()


@projection(on=Paid, into=Spending, key=Paid.user_id)
def good(e: Paid) -> Ops[Spending]:
    return ()


@projection(on=Paid, into=Spending, key=Paid.user_id, mode="later")  # expect-error[reportArgumentType, arg-type]  # fmt: skip
def another_mode(e: Paid) -> Ops[Spending]:
    return ()


def misuse(seen: Seen) -> None:
    good(seen)  # expect-error[reportArgumentType, arg-type]
    App(dsn="", modules=[], plugins=[print])  # expect-error[reportArgumentType, list-item]
