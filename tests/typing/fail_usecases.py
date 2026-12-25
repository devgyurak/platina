"""Misuse of ``@usecase``, ``bind`` and the direct call is a type error (#94, design 11.8)."""

from uuid import UUID

from platina import INJECTED, Changes, Col, Entity, Id, Now, Retry, pk, usecase


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()


@usecase
def pay(order: Order, count: int, *, now: Now = INJECTED) -> Changes:
    return Changes()


def misuse(order: Order, key: UUID) -> None:
    pay.bind(order=key, count=1)  # expect-error[reportArgumentType, arg-type]
    pay.bind(ordr=order, count=1)  # expect-error[reportCallIssue, call-arg]
    pay.bind(order=order)  # expect-error[reportCallIssue, call-arg]
    pay.bind(order, "1")  # expect-error[reportArgumentType, arg-type]
    pay(order, 1, now="today")  # expect-error[reportArgumentType, arg-type]
    pay(order)  # expect-error[reportCallIssue, call-arg]
    usecase(timeout=2)  # expect-error[reportCallIssue, reportArgumentType, call-overload]
    usecase(retry=3)  # expect-error[reportCallIssue, reportArgumentType, call-overload]
    Retry(4)  # expect-error[reportCallIssue, call-arg]


@usecase  # expect-error[reportCallIssue, reportArgumentType, arg-type]
def returns_nothing(order: Order) -> None:
    order.set()
