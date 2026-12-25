"""What the type checkers refuse of ``App`` (#21)."""

from platina import App, Changes, Col, Entity, Id, Pool, TxDefaults, pk, usecase


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()


@usecase
def keep(order: Order) -> Changes:
    return Changes()


App("postgresql://", modules=["shop"])  # expect-error[reportCallIssue, call-arg, misc]
App(dsn="postgresql://")  # expect-error[reportCallIssue, call-arg]
App(dsn="", modules="shop")  # expect-error[reportArgumentType, arg-type]
App(dsn="", modules=[Order])  # expect-error[reportArgumentType, list-item]
Pool(2, 20)  # expect-error[reportCallIssue, call-arg, misc]
TxDefaults(timeout=5)  # expect-error[reportArgumentType, arg-type]


async def misuse(app: App, order: Order) -> None:
    await app.run(keep.bind(order), order=order)  # expect-error[reportCallIssue, call-arg]
    await app.run(keep(order))  # expect-error[reportArgumentType, arg-type]
    await app.run(keep.bind(order), timeout=5)  # expect-error[reportArgumentType, arg-type]
    await app.run(keep.bind(order), idempotency_key=1)  # expect-error[reportArgumentType, arg-type]
    app.run_sync(keep)  # expect-error[reportArgumentType, arg-type]
