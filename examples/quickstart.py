"""Platina in one file: an order is placed, and then paid exactly once.

``platina internal-schema apply --dsn "$DATABASE_URL"`` creates the tables Platina keeps for itself;
then run ``python quickstart.py`` with ``DATABASE_URL`` set. The table of this file is created here.
"""

import enum
import os
from decimal import Decimal
from typing import cast

import psycopg

from platina import App, Changes, Col, Entity, Id, column, insert, pk, usecase

TABLE = """
CREATE TABLE IF NOT EXISTS quickstart_orders (
    id uuid PRIMARY KEY, status text NOT NULL, total numeric NOT NULL
)"""


class Status(enum.StrEnum):
    PENDING = "pending"
    PAID = "paid"


class Order(Entity, table="quickstart_orders"):
    id: Col[Id[Order]] = pk()
    total: Col[Decimal]
    status: Col[Status] = column(default=Status.PENDING)


class AlreadyPaid(Exception): ...


@usecase
def place(total: Decimal) -> Changes:
    order = Order(total=total)
    return insert(order).returning(order.id)


@usecase
def pay(order: Order) -> Changes:
    """A plain function: it gets the loaded order and returns what to change."""
    if order.status is Status.PAID:
        raise AlreadyPaid(order.id)
    return order.set(Order.status.to(Status.PAID))


def main() -> None:
    dsn = os.environ["DATABASE_URL"]
    with psycopg.connect(dsn) as connection:
        connection.execute(TABLE)
    app = App(dsn=dsn, modules=[__name__])
    app.seal()
    with app:
        order_id = app.run_sync(place.bind(total=Decimal("12.50"))).value
        paying = pay.bind(order=Order.ref(cast("Id[Order]", order_id)))
        first = app.run_sync(paying, idempotency_key=f"pay-{order_id}")
        # The client did not see the answer and asks again: nothing is paid twice.
        again = app.run_sync(paying, idempotency_key=f"pay-{order_id}")
        print(f"already done: {first.already_done}, then {again.already_done}")
        try:
            app.run_sync(paying)
        except AlreadyPaid:
            print("a new request to pay it is refused")


if __name__ == "__main__":
    main()
