from typing import reveal_type
from uuid import UUID

from prepare_variant import Entity

from platina import Col, Id, column, pk, version_column


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    number: Col[str] = column()
    note: Col[str] = column(default="")
    version: Col[int] = version_column()


o = Order(number="A-1")
reveal_type(Order.number)
reveal_type(o.number)
reveal_type(Order.__init__)
s = {o}
Order()  # missing number
Order(number="A", id=UUID(int=1))  # id not a parameter
Order(number="A", version=1)  # version not a parameter
o.number = "x"  # frozen


class NoTable(Entity):  # missing table=
    x: Col[int] = column()


class BadTable(Entity, table=1):  # wrong type
    x: Col[int] = column()


class Reserved(Entity, table="r"):
    set: Col[int] = column()  # reserved name


reveal_type(Order.ref(UUID(int=1)))
