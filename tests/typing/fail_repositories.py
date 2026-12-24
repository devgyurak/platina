"""Rejected uses of ``Repository`` / ``Finder`` and of refs (#11, design 4.3)."""

from platina import Col, Entity, Finder, Id, Repository, column, pk


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    number: Col[str] = column(unique=True)


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    label: Col[str]


class Counter(Entity, table="counters"):
    id: Col[int] = pk(generated="identity")


class OrderRepo(Repository[Order]):
    by_number = Finder(Order.number)
    by_label = Finder(Wallet.label)


orders = OrderRepo()

orders.by_number(42)  # expect-error[reportArgumentType, arg-type]: a value of the column's type
orders.by_number()  # expect-error[reportCallIssue, call-arg]: a Finder needs its value
# Another entity's Finder is rejected where it is read.
orders.by_label("a")  # expect-error[reportAttributeAccessIssue, reportUnknownMemberType, arg-type]
Finder("number")  # expect-error[reportArgumentType, arg-type]: a column, not its name
Order.ref("A-1")  # expect-error[reportArgumentType, arg-type]: a key, not a string
Order.ref(None)  # expect-error[reportArgumentType, arg-type]: a missing row has no ref
Counter.ref(7)  # expect-error[reportArgumentType, arg-type]: a gap, correct at run time (8.2)
