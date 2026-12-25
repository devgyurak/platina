"""What a use case gets for the rows of its loads (#17, design 4.7)."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from platina.core.errors import (
    DatabaseError,
    NotFound,
    RelationNotLoaded,
    UsageError,
    VersionMismatch,
)
from platina.core.snapshot.partial import FilteredRows
from tests.support.commits import key
from tests.support.replay import ORDER_ROW, START, WALLET_ROW, got, load_only, numbers_of, replay

ORDER = "order=Order.ref(key(11))"
USER = "user=User.ref(key(1))"


SEOUL = timezone(timedelta(hours=9))


def item_row(number, order=11):
    return (key(number), key(order), number, None, START, 4)


def allocation_row(number, item):
    return (key(number), key(item), START, 1)


def role_row(number, parent=None):
    return (key(number), key(1), parent)


# --------------------------------------------------------------------------- rows and relations


def test_a_row_has_its_columns_and_its_embedded_value():
    # when
    order = got(load_only("order: Order", ORDER, [[ORDER_ROW]]))
    # then
    assert (order.id, order.number, order.count, order.paid_at) == (key(11), 7, 3, None)
    assert order.price == type(order.price)(amount=10)


def test_nested_relations_are_given_to_the_rows_they_belong_to():
    # given
    parameters = "order: Annotated[Order, Load(Order.items.load(Item.allocations), Order.user)]"
    items = [item_row(21), item_row(22)]
    allocations = [allocation_row(31, 22), allocation_row(32, 22)]
    # when
    order = got(load_only(parameters, ORDER, [[ORDER_ROW], items, allocations, [(key(1),)]]))
    # then
    assert numbers_of(order.items) == [21, 22]
    assert order.items[0].allocations == ()
    assert numbers_of(order.items[1].allocations) == [31, 32]
    assert order.user.id == key(1)


def test_a_single_relation_without_a_row_is_none():
    # when
    role = got(
        load_only(
            "role: Annotated[Role, Load(Role.parent)]",
            "role=Role.ref(key(51))",
            [[role_row(51)], []],
        )
    )
    # then
    assert role.parent is None


def test_a_part_of_a_relation_does_not_pass_for_all_of_it():
    # given
    declared = "order: Annotated[Order, Load(Order.items.where(Item.count > 1))]"
    # when
    order = got(load_only(declared, ORDER, [[ORDER_ROW], [item_row(21)]]))
    # then
    assert isinstance(order.items, FilteredRows)
    assert numbers_of(order.items) == [21]


def test_a_relation_that_was_not_declared_is_not_loaded():
    # given
    order = got(load_only("order: Order", ORDER, [[ORDER_ROW]]))
    # when / then
    with pytest.raises(RelationNotLoaded, match=r"Order\.items is not loaded"):
        _ = order.items


@pytest.mark.parametrize(("rows", "size"), [([(key(11), 3)], 3), ([], 0)])
def test_a_count_has_a_length(rows, size):
    # when
    order = got(
        load_only("order: Annotated[Order, Load(Order.items.count())]", ORDER, [[ORDER_ROW], rows])
    )
    # then
    assert len(order.items) == size


@pytest.mark.parametrize(("rows", "found"), [([(key(11),)], True), ([], False)])
def test_an_existence_is_true_or_false(rows, found):
    # when
    order = got(
        load_only("order: Annotated[Order, Load(Order.items.exists())]", ORDER, [[ORDER_ROW], rows])
    )
    # then
    assert bool(order.items) is found


# --------------------------------------------------------------------------- the bound row


def test_a_bound_row_that_does_not_exist_is_not_found():
    # when
    trace = replay(load_only("order: Order", ORDER, [[]]))
    # then
    assert isinstance(trace.error, NotFound)
    assert "order: the bound ref names no Order" in str(trace.error)
    assert trace.names == ["Pipeline", "Rollback"]


def test_an_optional_row_bound_to_none_is_none():
    # when
    order = got(load_only("order: Order | None", "order=None", []))
    # then
    assert order is None


def test_a_row_that_must_be_there_is_not_bound_to_none():
    # when
    trace = replay(load_only("order: Order", "order=None", []))
    # then
    assert isinstance(trace.error, UsageError)
    assert "order was bound to None, not a ref of Order" in str(trace.error)


PAGE = (
    'from platina import version_column\nclass Page(Entity, table="pages"):\n'
    "    id: Col[Id[Page]] = pk()\n    rev: Col[int] = version_column()\n"
)


def test_a_version_other_than_the_expected_one_is_not_retried():
    # given
    given = load_only(
        "page: Page",
        "page=Page.ref(key(1), expected_version=4)",
        [[(key(1), 5)]],
        before=PAGE,
    )
    # when
    trace = replay(given)
    # then
    assert isinstance(trace.error, VersionMismatch)
    assert trace.error.field == "rev"
    assert "page has rev 5, not the expected 4" in str(trace.error)
    assert trace.names == ["Pipeline", "Rollback"]


# --------------------------------------------------------------------------- dependent rows

WHEN = (
    "order: Order, wallet: Annotated[Wallet | None, Load.when("
    "Order.count > 2, match=Wallet.user_id == Order.user_id{missing})] = INJECTED"
)


def conditional(row, missing=""):
    return load_only(WHEN.format(missing=missing), ORDER, [[ORDER_ROW], row], names="wallet")


def test_a_conditional_row_is_the_row_or_none():
    # when
    found, unwanted = got(conditional([WALLET_ROW])), got(conditional([]))
    # then
    assert found.id == key(41)
    assert unwanted is None


def test_a_conditional_row_that_is_missing_is_not_found_unless_it_may_be():
    # given
    nothing = (None, None, None)
    # when
    trace = replay(conditional([nothing]))
    allowed = got(conditional([nothing], ', missing="none"'))
    # then
    assert isinstance(trace.error, NotFound)
    assert 'missing="none"' in str(trace.error)
    assert allowed is None


def test_a_list_of_refs_keeps_its_order_and_its_duplicates():
    # given
    before = (
        "def twice(order: Order) -> list[Item]:\n"
        "    return [Item.ref(key(22)), Item.ref(key(21)), Item.ref(key(22))]\n"
    )
    given = _items_after(before, "twice", [item_row(21), item_row(22)])
    # when
    items = got(given)
    # then
    assert numbers_of(items) == [22, 21, 22]


def test_a_ref_of_a_list_without_a_row_is_not_found():
    # given
    before = "def one(order: Order) -> list[Item]:\n    return [Item.ref(key(22))]\n"
    # when
    trace = replay(_items_after(before, "one", []))
    # then
    assert isinstance(trace.error, NotFound)


@pytest.mark.parametrize(
    ("returned", "described"),
    [
        ("order", "a row of Order"),
        ("[order]", "a list with a row of Order"),
        ("[Order.ref(key(11))]", "a list with a ref of Order"),
        ("[None]", "a list with None"),
        ("None", "None"),
        ("7", "int"),
        ("''", "str"),
        ("b''", "bytes"),
    ],
)
def test_a_load_function_that_returns_no_refs_is_reported(returned, described):
    # given
    before = f"def odd(order: Order) -> list[Item]:\n    return {returned}\n"
    # when
    trace = replay(_items_after(before, "odd", []))
    # then
    assert isinstance(trace.error, UsageError)
    assert f"odd(...), which loads items, returned {described}, not a list of refs of Item" in str(
        trace.error
    )


def test_the_version_of_each_row_of_a_list_is_checked():
    # given
    before = (
        f"{PAGE}def pages(order: Order) -> list[Page]:\n"
        "    return [Page.ref(key(1)), Page.ref(key(2), expected_version=4)]\n"
    )
    given = load_only(
        "order: Order, found: Annotated[Sequence[Page], Load.after(pages)] = INJECTED",
        ORDER,
        [[ORDER_ROW], [(key(1), 5), (key(2), 5)]],
        before=before,
        names="found",
    )
    # when
    trace = replay(given)
    # then
    assert isinstance(trace.error, VersionMismatch)


def test_any_sequence_of_refs_will_do():
    # given
    before = (
        "from collections import deque\ndef queue(order: Order) -> Sequence[Item]:\n"
        "    return deque([Item.ref(key(21))])\n"
    )
    # when
    items = got(_items_after(before, "queue", [item_row(21)]))
    # then
    assert numbers_of(items) == [21]


def _wallet_after(returns, body, rows, missing=""):
    return load_only(
        f"order: Order, wallet: Annotated[Wallet | None, Load.after(fn{missing})] = INJECTED",
        ORDER,
        [[ORDER_ROW], rows],
        before=f"def fn(order: Order) -> {returns}:\n    return {body}\n",
        names="wallet",
    )


def test_one_ref_without_a_row_is_not_found_unless_it_may_be():
    # when
    trace = replay(_wallet_after("Wallet | None", "Wallet.ref(key(41))", []))
    allowed = got(_wallet_after("Wallet | None", "Wallet.ref(key(41))", [], ', missing="none"'))
    # then
    assert isinstance(trace.error, NotFound)
    assert 'missing="none"' in str(trace.error)
    assert allowed is None


@pytest.mark.parametrize(
    ("body", "described"),
    [
        ("None", "None"),
        ("7", "int"),
        ("Order.ref(key(11))", "a ref of Order"),
        ("order", "a row of Order"),
    ],
)
def test_a_load_function_that_returns_other_than_it_declares_is_reported(body, described):
    # when
    trace = replay(_wallet_after("Wallet", body, []))
    # then
    assert isinstance(trace.error, UsageError)
    assert f"fn(...), which loads wallet, returned {described}, not a ref of Wallet" in str(
        trace.error
    )


ROW_SET = "def those(order: Order) -> RowSet[Item]:\n    return "
MATCHING = f"{ROW_SET}Item.where(Item.order_id == order.id, Item.count > order.count)\n"


def test_a_row_set_gives_the_rows_that_match_or_none():
    # when
    items = got(_items_after(MATCHING, "those", [item_row(21), item_row(22)]))
    none = got(_items_after(MATCHING, "those", []))
    # then
    assert (numbers_of(items), none) == ([21, 22], ())


@pytest.mark.parametrize(
    ("returned", "got"),
    [
        ("[Item.ref(key(21))]", "returned list"),
        ("None", "returned None"),
        ("Wallet.where(Wallet.order_id == order.id)", "returned rows of Wallet"),
    ],
)
def test_a_load_function_that_returns_no_row_set_is_reported(returned, got):
    # when
    trace = replay(_items_after(f"{ROW_SET}{returned}\n", "those", []))
    # then
    assert isinstance(trace.error, UsageError)
    assert f"those(...), which loads items, {got}, not a row set of Item" in str(trace.error)


def test_an_exception_of_a_load_function_leaves_unchanged():
    # given
    before = "def broken(order: Order) -> list[Item]:\n    raise LookupError('mine')\n"
    # when
    trace = replay(_items_after(before, "broken", []))
    # then
    assert isinstance(trace.error, LookupError)
    assert trace.names == ["Pipeline", "Rollback"]


def test_a_mistake_in_a_load_function_says_what_was_being_loaded():
    # given
    before = "def broken(order: Order) -> list[Item]:\n    return Item.where(order.id == None)\n"
    # when
    trace = replay(_items_after(before, "broken", []))
    # then
    assert isinstance(trace.error, UsageError)
    assert "  In: broken(...), which loads items\n" in str(trace.error)
    assert trace.error.usecase is not None
    assert trace.error.location is not None


def _items_after(before, name, rows):
    return load_only(
        f"order: Order, items: Annotated[Sequence[Item], Load.after({name})] = INJECTED",
        ORDER,
        [[ORDER_ROW], rows],
        before=before,
        names="items",
    )


# --------------------------------------------------------------------------- recursive rows


def _tree(steps):
    parameters = (
        "user: User, roles: Annotated[Sequence[Role], "
        "Load.recursive(start=User.roles, via=Role.parent, max_depth=2)] = INJECTED"
    )
    rows = [(0, *role_row(51, key(52))), (steps, *role_row(52))]
    return load_only(parameters, USER, [[(key(1),)], rows], names="roles")


def test_a_tree_gives_the_rows_up_to_its_depth():
    # when
    first, second = got(_tree(steps=2))
    # then
    assert (first.id, second.id) == (key(51), key(52))


def test_a_row_past_the_depth_is_an_error_and_never_left_out():
    # when
    trace = replay(_tree(steps=3))
    # then
    assert isinstance(trace.error, UsageError)
    assert "max_depth=2" in str(trace.error)


# --------------------------------------------------------------------------- values


def test_an_enum_is_read_as_its_member():
    # when
    paint = got(_paint("red"))
    # then
    assert paint.color.name == "RED"


def test_a_value_that_is_no_member_is_reported_with_its_column():
    # when
    trace = replay(_paint("mauve"))
    # then
    assert isinstance(trace.error, DatabaseError)
    assert trace.error.field == "color"
    assert trace.error.usecase == "shop.usecases.run_act"
    assert "mauve" not in str(trace.error)


def test_an_enum_that_fails_in_its_own_way_is_reported_too():
    # when
    trace = replay(
        _paint("mauve", "    @classmethod\n    def _missing_(cls, value):\n        {}[value]\n")
    )
    # then
    assert isinstance(trace.error, DatabaseError)
    assert trace.error.field == "color"


@pytest.mark.parametrize(
    ("stored", "loaded"),
    [
        (datetime(2026, 7, 1, 9, tzinfo=SEOUL), "2026-07-01T00:00:00+00:00"),
        (datetime(2026, 7, 1, tzinfo=UTC), "2026-07-01T00:00:00+00:00"),
        (None, "None"),
    ],
)
def test_a_time_is_read_in_utc_in_a_field_and_in_a_value(stored, loaded):
    # when
    visit = got(_visit(stored))
    # then
    assert visit.said == (loaded, loaded)


def _visit(stored):
    before = (
        "from datetime import datetime\n@value\nclass Stay:\n    end: Col[datetime | None]\n"
        'class Visit(Entity, table="visits"):\n    id: Col[Id[Visit]] = pk()\n'
        "    start: Col[datetime | None]\n    stay: Col[Stay] = embedded(prefix='stay_')\n"
        "    @property\n    def said(self):\n"
        "        return tuple(str(at and at.isoformat()) for at in (self.start, self.stay.end))\n"
    )
    row = (key(1), stored, stored)
    return load_only("visit: Visit", "visit=Visit.ref(key(1))", [[row]], before=before)


def _paint(stored, more=""):
    before = (
        "from enum import Enum\nclass Color(Enum):\n    RED = 'red'\n"
        + more
        + 'class Paint(Entity, table="paints"):\n    id: Col[Id[Paint]] = pk()\n    color: Col[Color]\n'
    )
    return load_only("paint: Paint", "paint=Paint.ref(key(1))", [[(key(1), stored)]], before=before)
