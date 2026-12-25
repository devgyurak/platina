"""What the type checkers refuse of the query path (#24)."""

from platina import App, Col, Entity, Id, Repository, Select, count, dto, pk, query, raw, select
from platina.core.model.queries import Count


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    number: Col[str]


@dto
class Summary:
    id: Id[Order]


class OrderRepo(Repository[Order]):
    @query
    def all(self, number: str) -> Select[Summary]:
        return select(Summary, id=Order.id).where(Order.number == number)

    @query  # expect-error[reportArgumentType, type-var]
    def nothing(self) -> int:
        return 1


orders = OrderRepo()
row = Summary(id=Order.ref)  # expect-error[reportArgumentType, arg-type]
Summary()  # expect-error[reportCallIssue, call-arg]
select(Summary, id="id")  # expect-error[reportArgumentType, arg-type]
select(Summary, id=Order.id).where(Order.number)  # expect-error[reportArgumentType, arg-type]
select(Summary, id=Order.id).where()  # expect-error[reportCallIssue, call-arg]
select(Summary, id=Order.id).join(Order.number)  # expect-error[reportArgumentType, arg-type]
select(Summary, id=Order.id).order_by("id")  # expect-error[reportArgumentType, arg-type]
count("id")  # expect-error[reportArgumentType, arg-type]
Count()  # expect-error[reportCallIssue, call-arg]: Count has no public constructor
raw(Summary, "SELECT 1 AS id")  # expect-error[reportArgumentType, arg-type]
orders.all(1)  # expect-error[reportArgumentType, arg-type]


async def misuse(app: App) -> None:
    rows = await app.query(orders.all("a"))
    rows[0].id = rows[1].id  # expect-error[reportAttributeAccessIssue, misc]
    rows[0].set()  # expect-error[reportUnknownMemberType, reportAttributeAccessIssue, attr-defined]
    await app.query(Order.id)  # expect-error[reportArgumentType, arg-type]
    app.read()  # expect-error[reportCallIssue, call-arg]
    app.read(consistency="statement")  # expect-error[reportArgumentType, arg-type]
