"""Seal's checks of load declarations and the plan they give (#14, design 4.7, 4.13)."""

import pytest

from platina import SealError
from platina.core.expr.refs import ColumnRef
from platina.core.plan.load_plan import AfterLoad, RecursiveLoad, RootLoad, WhenLoad
from tests.support.loads import (
    MODULE,
    names,
    plan_of,
    record_of_act,
    seal,
    shop,
    tree,
    wheres,
)
from tests.support.usecases import filled_with, seal_declarations, untyped

FILE = "/srv/shop/usecases.py"
WHEN = "Load.when(Order.count == 1, match=Wallet.user_id == Order.user_id)"

AGAIN = (
    "def again(order: Order | None) -> Order | None: ...\n"
    "def role_of(items: Item) -> Role | None: ...\n"
)

# --------------------------------------------------------------------------- the plan


def test_a_use_case_without_rows_has_one_empty_stage():
    # when
    plan = plan_of("count: int")
    # then
    assert plan.stages == ((),)


def test_rows_the_caller_names_load_in_stage_one():
    # given
    module = shop("order: Order, count: int, user: User | None")
    # when
    plan = seal(module)[f"{MODULE}.act"].loads
    # then
    assert plan.stages == (
        (
            RootLoad("order", module.Order, False, ()),
            RootLoad("user", module.User, True, ()),
        ),
    )


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("Load()", []),
        ("Load(Order.items, Order.user)", ["items", "user"]),
        ("Load(Order.items.count())", [("items", "count", [])]),
        ("Load(Order.items.exists(), Order.user)", [("items", "exists", []), "user"]),
        (
            "Load(Order.items.load(Item.allocations), Order.user.load(User.roles))",
            [("items", "rows", ["allocations"]), ("user", "rows", ["roles"])],
        ),
        ("orders.payable", ["user"]),
    ],
)
def test_the_paths_of_a_row_load_with_it(declaration, expected):
    # when
    plan = plan_of(
        f"order: Annotated[Order, {declaration}]", repository="payable = Profile(Order.user)"
    )
    # then
    assert names(plan) == [["order"]]
    assert tree(untyped(plan.stages[0][0]).paths) == expected


def test_a_partial_load_keeps_its_predicate_at_every_depth():
    # given
    module = shop(
        "order: Annotated[Order, few]",
        before="few = Load(Order.items.where(Item.count > 1).load("
        "Item.allocations.where(Allocation.size > 2)))",
    )
    # when
    plan = seal(module)[f"{MODULE}.act"].loads
    # then
    assert wheres(untyped(plan.stages[0][0]).paths) == [
        (module.Item.count > 1).node,
        (module.Allocation.size > 2).node,
    ]


@pytest.mark.parametrize(
    ("load", "missing_ok"),
    [
        ("Load.after(user_wallet)", False),
        ('Load.after(user_wallet, missing="none")', True),
        ('Load.after(user_wallet, missing="none").load(Wallet.owner)', True),
    ],
)
def test_load_after_keeps_whether_a_row_may_be_missing(load, missing_ok):
    # when
    plan = plan_of(f"order: Order, w: Annotated[Wallet | None, {load}] = INJECTED")
    # then
    assert untyped(plan.stages[1][0]).missing_ok is missing_ok


@pytest.mark.parametrize(
    ("declaration", "found"),
    [
        (f"order: Order | None, w: Annotated[Wallet | None, {WHEN}] = INJECTED", WhenLoad),
        (
            "user: User | None, roles: Annotated[Sequence[Role], Load.recursive("
            "start=User.roles, via=Role.parent, max_depth=3)] = INJECTED",
            RecursiveLoad,
        ),
    ],
    ids=["when", "recursive"],
)
def test_a_folded_load_may_read_a_row_that_is_optional(declaration, found):
    # when
    plan = plan_of(declaration)
    # then
    assert isinstance(plan.stages[0][1], found)


def test_a_folded_load_reads_the_one_row_beside_a_sequence_of_the_same_entity():
    # when
    plan = plan_of(
        "order: Order, others: Annotated[Sequence[Order], Load.after(orders_of)] = INJECTED, "
        f"w: Annotated[Wallet | None, {WHEN}] = INJECTED",
        before="def orders_of(order: Order) -> list[Order]: ...",
    )
    # then
    assert untyped(plan.stages[0][1]).source == "order"


def test_a_declaration_is_found_beside_none_and_through_an_alias():
    # when
    plan = plan_of(
        "order: Loaded | None", before="type Loaded = Annotated[Order, Load(Order.user)]"
    )
    # then
    assert untyped(plan.stages[0][0]).optional
    assert tree(untyped(plan.stages[0][0]).paths) == ["user"]


def test_load_when_shares_the_stage_of_the_row_it_reads():
    # given
    module = shop(f"wallet: Annotated[Wallet | None, {WHEN}] = INJECTED, *, order: Order")
    # when
    record = seal(module)[f"{MODULE}.act"]
    # then
    when = record.loads.stages[0][0]
    assert names(record.loads) == [["wallet", "order"]]
    assert isinstance(when, WhenLoad)
    assert (when.source, when.missing_ok) == ("order", False)
    assert when.column == ColumnRef(module.Wallet, "user_id")
    assert when.equals == ColumnRef(module.Order, "user_id")
    assert filled_with(record) == [("wallet", "load"), ("order", None)]


def test_the_sides_of_match_can_be_written_either_way():
    # when
    plan = plan_of(
        "order: Order, wallet: Annotated[Wallet | None, Load.when(Order.count == 1, "
        'match=Order.user_id == Wallet.user_id, missing="none")] = INJECTED'
    )
    # then
    when = untyped(plan.stages[0][1])
    assert (when.column.owner.__name__, when.equals.owner.__name__) == ("Wallet", "Order")
    assert when.missing_ok


def test_load_after_runs_one_stage_after_its_arguments():
    # given
    before = (
        "def wallet_again(wallet: Wallet | None, order: Order) -> Wallet | None: ...\n"
        "def now_wallet(now: Now, count: int) -> Wallet: ...\n"
    )
    # when
    plan = plan_of(
        "order: Order, count: int, now: Now = INJECTED, "
        "first: Annotated[Wallet | None, Load.after(user_wallet)] = INJECTED, "
        "wallet: Annotated[Wallet | None, Load.after(user_wallet)] = INJECTED, "
        "third: Annotated[Wallet | None, Load.after(wallet_again)] = INJECTED, "
        "clock: Annotated[Wallet, Load.after(now_wallet)] = INJECTED",
        before=before,
    )
    # then
    assert names(plan) == [["order"], ["first", "wallet", "clock"], ["third"]]


@pytest.mark.parametrize(
    "returns", ["list[Item]", "Sequence[Item]", "tuple[Item, ...]", "Alias", "Items", "Named"]
)
def test_a_function_that_returns_several_rows_fills_a_sequence(returns):
    # given
    before = f"type Alias = list[Item]\ndef several(order: Order) -> {returns}: ...\n"
    load = "Load.after(several).load(Item.allocations)"
    # when
    plan = plan_of(
        f"order: Order, items: Annotated[Sequence[Item], {load}] = INJECTED", before=before
    )
    # then
    after = plan.stages[1][0]
    assert isinstance(after, AfterLoad)
    assert (after.many, after.arguments, tree(after.paths)) == (True, ("order",), ["allocations"])


def test_load_recursive_shares_the_stage_of_the_row_it_starts_from():
    # when
    plan = plan_of(
        "user: User, roles: Annotated[Sequence[Role], Load.recursive(start=User.roles, "
        "via=Role.parent, max_depth=10)] = INJECTED"
    )
    # then
    recursive = plan.stages[0][1]
    assert names(plan) == [["user", "roles"]]
    assert isinstance(recursive, RecursiveLoad)
    assert (recursive.source, recursive.max_depth) == ("user", 10)
    assert tree([recursive.start, recursive.via]) == ["roles", "parent"]


# --------------------------------------------------------------------------- refused


def test_a_dependent_load_without_the_marker_shows_the_line_to_write():
    # when
    with pytest.raises(SealError) as raised:
        record_of_act(
            "order: Order, wallet: PointWallet",
            before=f"type PointWallet = Annotated[Wallet | None, {WHEN}]",
        )
    # then
    assert (
        "act's parameter wallet is filled by a dependent load (Load.when) but has no default"
        in (str(raised.value))
    )
    assert "Fix: write wallet: PointWallet = INJECTED (the runner fills it; bind and" in str(
        raised.value
    )


def test_a_flat_path_shows_the_nested_one_to_write():
    # when
    with pytest.raises(SealError) as raised:
        seal(
            shop(
                "order: Annotated[Order, orders.releasable]",
                repository="pass",
                before="Orders.releasable = Profile(Order.items, Item.allocations)",
                file=FILE,
            )
        )
    # then
    message = str(raised.value)
    assert message.startswith(
        "Profile(Order.items, Item.allocations) has a path that does not start at Order: "
        "Item.allocations\n  Location: shop/usecases.py:"
    )
    assert "Fix: write the path on the relation it continues: Profile(Order.items.load(" in message


def test_a_constant_date_shows_the_use_case_and_the_value():
    # when
    with pytest.raises(SealError) as raised:
        seal(
            shop(
                "order: Annotated[Order, recent]",
                before="recent = Load(Order.items.where(Item.created_at > START))",
                file=FILE,
            )
        )
    # then
    message = str(raised.value)
    assert message.startswith(
        "the partial load Order.items.where(...) compares Item.created_at with a constant datetime"
    )
    assert "  Used by: act (shop/usecases.py:" in message
    assert "  Value: 2026-11-26 09:14:03+00:00, fixed when the declaration was" in message


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        # which rows a parameter is
        ("orders: list[Order]", "names rows in a type no load can fill"),
        ("order: Order | User", "names rows in a type no load can fill"),
        ("orders: Sequence[Order]", "is several rows, but no dependent load fills it"),
        (
            "orders: Annotated[Sequence[Order], Load(Order.user)]",
            "is several rows, but no dependent load fills it",
        ),
        ("n: Annotated[int, Load(Order.user)]", "has a Load but is not a row of an entity"),
        (
            "order: Annotated[Order, Load(Order.user), Load(Order.items)]",
            "has 2 load declarations",
        ),
        (
            "x: tuple[Annotated[Order, Load(Order.user)], int]",
            "has a load declaration inside its type",
        ),
        ("order: Annotated[Order, Load(Order.user)] = INJECTED", "defaults to INJECTED"),
        ("order: Annotated[Order, Order.items]", "which is not a load declaration"),
        ("order: Annotated[Order, Order.items.count()]", "which is not a load declaration"),
        ("order: Annotated[Order, Load]", "which is not a load declaration"),
        # paths
        ("order: Annotated[Order, Load(User.roles)]", "does not start at Order: User.roles"),
        (
            "order: Annotated[Order, Load(Order.items, Order.items.count())]",
            "loads Order.items twice",
        ),
        (
            "order: Annotated[Order, Load(Order.items.where(Item.count > Order.count))]",
            "compares Order.count, which is not a column of Item",
        ),
        (
            "order: Annotated[Order, Load(Order.items.load("
            "Item.allocations.where(Allocation.at < START)))]",
            "Item.allocations.where(...) compares Allocation.at with a constant datetime",
        ),
        (
            "order: Annotated[Order, Load(Order.items.where(Item.created_at.in_(START)))]",
            "with a constant datetime",
        ),
        (
            "order: Annotated[Order, Load(Order.items.where(Item.count > 0, "
            "Item.created_at < START))]",
            "with a constant datetime",
        ),
        ("orders: Sequence[Order] | None", "names rows in a type no load can fill"),
        # Load.when
        (f"order: Order, w: Annotated[Wallet, {WHEN}] = INJECTED", "is not optional"),
        (
            f"src: Order, dst: Order, w: Annotated[Wallet | None, {WHEN}] = INJECTED",
            "is ambiguous. act has two parameters of type Order (src, dst)",
        ),
        (f"w: Annotated[Wallet | None, {WHEN}] = INJECTED", "act has no parameter that is one"),
        (
            "order: Order, w: Annotated[Wallet | None, Load.when(User.id.in_(), "
            "match=Wallet.user_id == Order.user_id)] = INJECTED",
            "reads User.id, but match= takes the row from Order.user_id",
        ),
        (
            "order: Order, w: Annotated[Wallet | None, Load.when(Order.count == 1, "
            "match=Wallet.order_id == Order.id)] = INJECTED",
            "finds Wallet by Wallet.order_id, which several rows can share",
        ),
        (
            "order: Order, w: Annotated[Wallet | None, Load.when(Order.count == 1, "
            "match=Wallet.user_id > Order.user_id)] = INJECTED",
            "does not compare two columns with ==",
        ),
        (
            "order: Order, w: Annotated[Wallet | None, Load.when(Order.count == 1, "
            "match=Order.count == 1)] = INJECTED",
            "does not compare two columns with ==",
        ),
        (
            "order: Order, u: Annotated[User | None, Load.when(Order.count == 1, "
            "match=Wallet.user_id == Order.user_id)] = INJECTED",
            "and neither is a column of User",
        ),
        (
            "role: Role, up: Annotated[Role | None, Load.when(Role.parent_id.is_not_null(), "
            "match=Role.id == Role.parent_id)] = INJECTED",
            "two columns of Role",
        ),
        (
            "order: Order, w: Annotated[Wallet | None, Load.when(Order.due == date(2026, 1, 1), "
            "match=Wallet.user_id == Order.user_id)] = INJECTED",
            "the condition of Load.when compares Order.due with a constant date",
        ),
        # Load.after
        (
            "order: Order, w: Annotated[Wallet, Load.after(user_wallet)] = INJECTED",
            "is not optional, but Load.after(user_wallet) may return None",
        ),
        (
            'order: Order, w: Annotated[Wallet, Load.after(wallet_of, missing="none")] = INJECTED',
            'is not optional, but Load.after(wallet_of) has missing="none"',
        ),
        (
            "order: Order, u: Annotated[User | None, Load.after(user_wallet)] = INJECTED",
            "is User | None, but Load.after(user_wallet) returns Wallet | None",
        ),
        (
            "order: Order, i: Annotated[Item, Load.after(items_of)] = INJECTED",
            "is Item, but Load.after(items_of) returns Sequence[Item]",
        ),
        (
            "o: Order, w: Annotated[Wallet | None, Load.after(user_wallet)] = INJECTED",
            "takes order, but act has no parameter order",
        ),
        (
            "order: User, w: Annotated[Wallet | None, Load.after(user_wallet)] = INJECTED",
            "takes order as Order, but act's parameter order is User",
        ),
        (
            "order: int, w: Annotated[Wallet | None, Load.after(user_wallet)] = INJECTED",
            "takes order as Order, but act's parameter order is int",
        ),
        (
            "order: Order | None, w: Annotated[Wallet | None, Load.after(user_wallet)] = INJECTED",
            "but act's parameter order may be None",
        ),
        (
            "order: Annotated[Order | None, Load.after(again)] = INJECTED",
            "wait for each other: order <- order",
        ),
        (
            "order: Order, x: Annotated[Items, Load.after(items_of)] = INJECTED",
            "act's parameter x has a Load.after but is not a row of an entity",
        ),
        # Load.recursive
        (
            "user: User, r: Annotated[Role | None, Load.recursive(start=User.roles, "
            "via=Role.parent, max_depth=2)] = INJECTED",
            "is filled by Load.recursive but is one row",
        ),
        (
            "order: Order, r: Annotated[Sequence[Role], Load.recursive(start=Order.items, "
            "via=Role.parent, max_depth=2)] = INJECTED",
            "start= of Load.recursive leads to Item",
        ),
        (
            "user: User, r: Annotated[Sequence[Role], Load.recursive(start=User.roles, "
            "via=User.roles, max_depth=2)] = INJECTED",
            "via= of Load.recursive starts at User, not at Role",
        ),
        (
            "a: User, b: User, r: Annotated[Sequence[Role], Load.recursive(start=User.roles, "
            "via=Role.parent, max_depth=2)] = INJECTED",
            "keep one row of User: take the key of the other (`Id[User]`)",
        ),
        (
            "user: User, r: Annotated[Sequence[Role], Load.recursive(start=User.roles, "
            "via=Role.user, max_depth=2)] = INJECTED",
            "via= of Load.recursive leads to User",
        ),
        (
            "r: Annotated[Sequence[Role], Load.recursive(start=User.roles, via=Role.parent, "
            "max_depth=2)] = INJECTED",
            "reads a row of User, but act has no parameter that is one",
        ),
        (
            "order: Order, items: Annotated[Sequence[Item], Load.after(items_of)] = INJECTED, "
            "r: Annotated[Role | None, Load.after(role_of)] = INJECTED",
            "takes items as Item, but act's parameter items is Sequence[Item]",
        ),
    ],
)
def test_a_declaration_that_does_not_fit_its_parameter_is_refused(parameters, message):
    # given
    module = shop(parameters, before=AGAIN)
    # when
    with pytest.raises(SealError) as raised:
        seal(module)
    # then
    assert message in str(raised.value)


@pytest.mark.parametrize(
    ("function", "message"),
    [
        ("def fn(order: Order): ...", "Load.after(fn) has no return annotation"),
        ("def fn(order: Order) -> Entity: ...", "does not name one entity"),
        ("def fn(order: Order) -> Wallet | User: ...", "does not name one entity"),
        ("def fn(order: Order) -> list[Wallet | User]: ...", "does not name one entity"),
        ("def fn(order: Order) -> list[Wallet | None]: ...", "does not name one entity"),
        ("def fn(order: Order) -> list[Wallet] | None: ...", "does not name one entity"),
        ("def fn(order: Order) -> RowSet[Entity]: ...", "does not name one entity"),
        ("def fn(order: Order) -> RowSet[Wallet] | None: ...", "does not name one entity"),
        (
            "def fn(order: Order) -> RowSet[Wallet]: ...",
            "but Load.after(fn) returns RowSet[Wallet]",
        ),
        ("def fn(order: Order) -> 'Wallet': ...", "quotes a type inside an annotation"),
        ("def fn(order: Order) -> Missing: ...", "an annotation cannot be evaluated"),
        ("def fn(*order: Order) -> Wallet: ...", "which no name binds to"),
        ("def fn(order: Order, /) -> Wallet: ...", "which no name binds to"),
        ("def fn(now: Now) -> Wallet: ...", "act has no parameter now"),
        ("def fn(n: Now) -> Wallet: ...", "takes n: Now, but act's parameter n is not a Now"),
    ],
)
def test_a_function_that_does_not_say_what_it_loads_is_refused(function, message):
    # given
    parameters = "order: Order, n: int, w: Annotated[Wallet | None, Load.after(fn)] = INJECTED"
    module = shop(parameters, before=function)
    # when
    with pytest.raises(SealError) as raised:
        seal(module)
    # then
    assert message in str(raised.value)


def test_a_missing_clock_shows_the_parameter_to_add():
    # given
    parameters = "order: Order, w: Annotated[Wallet | None, Load.after(fn)] = INJECTED"
    # when
    with pytest.raises(SealError) as raised:
        record_of_act(parameters, before="def fn(now: Now) -> Wallet: ...")
    # then
    assert "Fix: add `now: Now = INJECTED` to act" in str(raised.value)


def test_missing_none_does_not_apply_to_several_rows():
    # given
    load = 'Load.after(items_of, missing="none")'
    # when / then
    with pytest.raises(SealError, match="returns several rows and takes missing=") as raised:
        record_of_act(f"order: Order, i: Annotated[Sequence[Item], {load}] = INJECTED")
    assert raised.value.hint == "leave out the keys that may have no row, and remove missing="


def test_missing_none_does_not_apply_to_a_row_set():
    # given
    load = 'Load.after(items_where, missing="none")'
    before = "def items_where(order: Order) -> RowSet[Item]: ..."
    # when / then
    with pytest.raises(SealError, match="returns several rows and takes missing=") as raised:
        record_of_act(
            f"order: Order, i: Annotated[Sequence[Item], {load}] = INJECTED", before=before
        )
    assert raised.value.hint == "remove it: a row set may be empty"


# --------------------------------------------------------------------------- repositories


@pytest.mark.parametrize(
    ("repository", "message"),
    [
        ("by_user = Finder(Order.user_id)", "Orders.by_user finds one row by Order.user_id"),
        ("by_price = Finder(Order.price.path(Money.amount))", "which several rows can share"),
        ("wrong = Profile(User.roles)", "has a path that does not start at Order: User.roles"),
    ],
)
def test_a_repository_is_checked_without_a_use(repository, message):
    # given
    module = shop("order: Order", repository=repository)
    # when
    with pytest.raises(SealError) as raised:
        seal(module)
    # then
    assert message in str(raised.value)


def test_a_repository_of_an_entity_outside_the_app_is_refused():
    # given
    module = shop("order: Order")
    # when / then
    with pytest.raises(SealError, match="Order is not part of the app"):
        seal_declarations(module.Orders)


def test_a_repository_finds_by_a_key_or_a_unique_column():
    # when
    record = record_of_act(
        "order: Order", repository="by_id = Finder(Order.id); by_number = Finder(Order.number)"
    )
    # then
    assert names(record.loads) == [["order"]]
