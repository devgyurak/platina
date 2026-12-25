"""``@dto``, ``select``, ``raw`` and ``@query``: what a query description refuses (#24)."""

from collections import deque
from dataclasses import FrozenInstanceError, dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from platina import Id, Query, UsageError, count, dto, query, raw, select
from platina.core.model.queries import Count
from tests.market.models import Address, Item, LegSide, Money, Order, OrderStatus, User
from tests.market.reading import OrderSummary, order_queries
from tests.support.operations import untyped
from tests.support.queries import assign, template

ANY: Any = object()


@dto
class Key:
    id: Id[Order]


@dto
class Line:
    order_id: Id[Order]
    variant: str


@dto
class MaybeLine:
    order_id: Id[Order]
    variant: str | None


@dto
class Counted:
    n: int


@dto
class NamedCount:
    n: str


@dto
class Wrong:
    id: Id[User]


@dto
class Buyer:
    user_id: Id[User]


@dto
class PlainKey:
    id: UUID


@dto
class Sum:
    total: Decimal


@dto
class Late:
    id: Id[Later]  # type: ignore[name-defined]  # pyright: ignore[reportUndefinedVariable]  # noqa: F821 - never defined


@dto
class Listed:
    ids: list[str]


@dto
class Embedded:
    total: Money


@dto
class Empty: ...


@dto
class Status:
    status: LegSide


@dto
class PerOrder:
    id: Id[Order]
    status: OrderStatus
    n: int


KEY = select(Key, id=Order.id)
LINE = select(MaybeLine, order_id=Order.id, variant=Item.variant)
PER_ORDER = select(PerOrder, id=Order.id, status=Order.status, n=count(Item.id)).join(Order.items)


def checked(described):
    return described.__platina_query__()


def test_a_dto_is_a_frozen_keyword_only_value():
    # given
    row = Counted(n=1)
    # when / then
    assert (row, hash(row)) == (Counted(n=1), hash(Counted(n=1)))
    with pytest.raises(FrozenInstanceError):
        assign(row, "n", 2)


def test_a_dataclass_and_an_entity_are_no_dto():
    # when / then
    with pytest.raises(UsageError, match="a dataclass already"):
        dto(dataclass(type("Plain", (), {})))
    with pytest.raises(UsageError, match="applied to the entity Order"):
        dto(Order)


@pytest.mark.parametrize(
    ("described", "message"),
    [
        (select(Late, id=Order.id), r"Late\.id has the type 'Later', which is not defined"),
        (raw(Listed, t"SELECT 1"), r"Listed\.ids has the type list\[str\], which no column has"),
        (raw(Embedded, t"SELECT 1"), r"Embedded\.total has the type Money"),
        (raw(Empty, t"SELECT 1"), "Empty has no fields"),
        (raw(Money, t"SELECT 1"), "Money is not a @dto class"),
        (select(Key), r"select\(Key, \.\.\.\) has no column for id"),
        (select(Key, id=Order.id, more=Order.status), "Key has no field more"),
        (select(Wrong, id=Order.id), r"Wrong\.id is Id\[User\], and Order\.id is Id\[Order\]"),
        (select(Status, status=Order.status), r"Status\.status is LegSide"),
        (select(NamedCount, n=count(Item.id)), r"NamedCount\.n is no int"),
        (select(Key, id=Order.user_id), r"Key\.id is Id\[Order\], and Order\.user_id"),
        (LINE, r"Item\.variant is not a column of what the query reads \(Order\)"),
        (LINE.join(User.addresses), r"Order\.id is not a column of what the query reads"),
        (LINE.join(Order.items).join(User.addresses), "which the query does not read yet"),
        (LINE.join(Order.items).join(Order.items), "reads Item a second time"),
        (KEY.where(Item.quantity > 1), r"Item\.quantity is not a column of what the query reads"),
        (KEY.where(Order.id == Item.order_id), r"Item\.order_id is not a column"),
        (KEY.where(Address.city.in_("Seoul")), r"Address\.city is not a column"),
        (KEY.where(User.default_address_id.is_null()), r"User\.default_address_id is not"),
        (KEY.order_by(Item.position.desc()), r"Item\.position is not a column"),
        (KEY.group_by(Item.id), r"Item\.id is not a column"),
        (
            select(Line, order_id=Order.id, variant=Item.variant).join(Order.items, outer=True),
            r"Line\.variant takes no None, and Item\.variant is NULL where the outer join",
        ),
        (
            select(Buyer, user_id=Order.user_id),
            r"Buyer\.user_id takes no None, and Order\.user_id",
        ),
        (PER_ORDER, r"Order\.id has several values in a group"),
        (PER_ORDER.group_by(Order.status), r"Order\.id has several values in a group"),
        (PER_ORDER.group_by(Order.id).order_by(Item.position), r"Item\.position has several"),
    ],
)
def test_a_description_that_cannot_run_is_refused_when_it_is_complete(described, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        checked(described)


@pytest.mark.parametrize(
    "described",
    [
        select(PlainKey, id=Order.id),
        LINE.join(Order.items),
        LINE.join(Order.items, outer=True),
        PER_ORDER.group_by(Order.id),
        PER_ORDER.group_by(Order.id, Order.status).order_by(Order.status),
        select(Counted, n=count(Order.id)),
        KEY.where(Order.status == OrderStatus.PAID, Order.user_id.is_null()).where(
            Order.status.in_(OrderStatus.PAID)
        ),
    ],
)
def test_a_description_that_can_run_is_accepted(described):
    # when
    shape, _ = checked(described)
    # then
    assert shape.cls is described.dto


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda: select(ANY, id=Order.id), "takes the class of its rows first"),
        (lambda: select(Key, id=ANY), r"select\(id=\.\.\.\) takes a column, not object"),
        (lambda: select(Key, id=Order.status == OrderStatus.PAID), "takes a column, not Pred"),
        (lambda: select(Sum, total=Order.total), "is a whole embedded value"),
        (lambda: select(Sum, total=Money.amount), "is a field of Money"),
        (lambda: count(ANY), r"count\(\.\.\.\) takes a column, not object"),
        (lambda: KEY.join(ANY), r"join\(\.\.\.\) takes a relation, not object"),
        (lambda: KEY.where(ANY), r"where\(\.\.\.\) takes predicates, not object"),
        (lambda: KEY.limit(-1), r"limit\(-1\) is not a number of rows"),
        (lambda: KEY.limit(ANY), "is not a number of rows"),
        (lambda: raw(Key, ANY), r"raw\(\.\.\.\) takes a t-string, not object"),
    ],
)
def test_a_wrong_argument_is_refused_at_its_call(build, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        build()


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        (template("SELECT ", 1, "r"), r"\{value\} is formatted"),
        (template("SELECT ", 1, spec=">5"), r"\{value\} is formatted"),
        (template("SELECT ", t"orders"), "a table or column name cannot be a value"),
        (template("SELECT ", {"a": 1}), "dict is not a type of a column"),
        (template("SELECT ", Money(amount=Decimal(1))), "Money is not a type of a column"),
        (template("SELECT ", datetime(2026, 1, 1)), "takes an aware datetime"),
        (template("SELECT ", b"a"), "bytes is not a type of a column"),
        (template("SELECT ", [1, "a"]), "have several types"),
        (template("SELECT ", [1, None]), "NoneType is not a type of a column"),
    ],
)
def test_a_value_that_cannot_be_bound_is_refused(statement, message):
    # when / then
    with pytest.raises(UsageError, match=message):
        raw(Key, statement)


def test_a_query_method_names_its_query_and_checks_it():
    # given
    @query
    def broken() -> Query[MaybeLine]:
        return LINE

    @query
    def nothing() -> Query[Key]:
        return ANY

    # when
    described = order_queries.summaries()
    # then
    assert (described.dto, described.name) == (
        OrderSummary,
        "tests.market.reading.OrderQueries.summaries",
    )
    with pytest.raises(UsageError, match=r"Item\.variant is not") as caught:
        broken()
    assert str(caught.value.usecase).endswith("broken")
    with pytest.raises(UsageError, match="returned object, not a query"):
        nothing()


def test_a_select_is_a_value_that_its_methods_do_not_change():
    # when
    KEY.where(Order.status == OrderStatus.PAID).limit(1).join(Order.items).group_by(Order.id)
    # then
    assert select(Key, id=Order.id) == KEY


@pytest.mark.parametrize("given", [(1, 2), deque([1, 2]), range(1, 3)])
def test_any_sequence_is_an_array(given):
    # given
    same = raw(Counted, t"SELECT 1 AS n WHERE 1 = ANY({[1, 2]})")
    # when
    made = raw(Counted, t"SELECT 1 AS n WHERE 1 = ANY({given})")
    # then
    assert made.__platina_query__() == same.__platina_query__()


def test_a_count_is_built_by_count_only():
    # when / then
    with pytest.raises(TypeError, match="no public constructor"):
        untyped(Count)(None)
