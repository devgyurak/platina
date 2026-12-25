"""The SQL of a load plan's stages (#16, design 4.7, 10.6). ``*`` stands for a row's columns."""

import pytest

from platina.core.engine.dialect import CompiledSQL
from platina.core.expr.nodes import And, Compare, Param
from platina.core.expr.refs import ColumnRef
from platina.core.expr.selects import SelectRows
from tests.support.commits import key
from tests.support.sql import (
    ODD,
    GreedyCompiler,
    Odd,
    odd_compiler,
    reads,
    row_set_reads,
    sealed_shop,
)

FOUND = 'SELECT t.* FROM "orders" AS t WHERE t."id" = %s::uuid'


def test_a_ref_loads_one_row_by_its_key():
    # when
    found = reads("order: Order", {"order": [("id", "K")]})
    # then
    assert found == {"order": CompiledSQL(FOUND, ("K",))}


def test_relations_are_found_through_the_condition_on_their_parent():
    # given: the ref names its row by a Finder's column, so no key is known
    parameters = "order: Annotated[Order, Load(Order.items, Order.user)]"
    # when
    found = reads(parameters, {"order": [("number", 7)]})
    # then
    assert found == {
        "order": CompiledSQL('SELECT t.* FROM "orders" AS t WHERE t."number" = %s::bigint', (7,)),
        "order.items": CompiledSQL(
            'SELECT t.* FROM "items" AS t WHERE t."order_id" IN '
            '(SELECT ti."id" FROM "orders" AS ti WHERE ti."number" = %s::bigint) '
            'ORDER BY t."id"',
            (7,),
        ),
        "order.user": CompiledSQL(
            'SELECT t.* FROM "users" AS t WHERE t."id" IN '
            '(SELECT ti."user_id" FROM "orders" AS ti WHERE ti."number" = %s::bigint)',
            (7,),
        ),
    }


def test_a_nested_path_keeps_the_filter_of_the_relation_it_continues():
    # given
    parameters = (
        "order: Annotated[Order, Load(Order.items.where(Item.count > 3).load(Item.allocations))]"
    )
    # when
    found = reads(parameters, {"order": [("id", "K")]})
    # then
    assert found == {
        "order": CompiledSQL(FOUND, ("K",)),
        "order.items": CompiledSQL(
            'SELECT t.* FROM "items" AS t '
            'WHERE t."order_id" = %s::uuid AND t."count" > %s::bigint ORDER BY t."id"',
            ("K", 3),
        ),
        "order.items.allocations": CompiledSQL(
            'SELECT t.* FROM "allocations" AS t WHERE t."item_id" IN '
            '(SELECT ti."id" FROM "items" AS ti '
            'WHERE ti."order_id" = %s::uuid AND ti."count" > %s::bigint) '
            'ORDER BY t."at", t."id"',
            ("K", 3),
        ),
    }


@pytest.mark.parametrize(
    ("size", "sql"),
    [
        (
            "count",
            'SELECT t."order_id", count(*) FROM "items" AS t WHERE t."order_id" = %s::uuid '
            'GROUP BY t."order_id"',
        ),
        (
            "exists",
            'SELECT t."id" FROM "orders" AS t WHERE t."id" = %s::uuid AND EXISTS '
            '(SELECT 1 FROM "items" AS c WHERE c."order_id" = t."id")',
        ),
    ],
)
def test_a_size_reads_no_rows(size: str, sql: str):
    # when
    found = reads(f"order: Annotated[Order, Load(Order.items.{size}())]", {"order": [("id", "K")]})
    # then
    assert found == {"order": CompiledSQL(FOUND, ("K",)), "order.items": CompiledSQL(sql, ("K",))}


def test_a_conditional_row_tells_a_false_condition_from_a_missing_row():
    # given
    declared = "LOAD = Load.when(Order.count > 5, match=Wallet.user_id == Order.user_id)"
    # when
    found = reads(
        "order: Order, wallet: Annotated[Wallet | None, LOAD] = INJECTED",
        {"order": [("id", "K")]},
        before=declared,
    )
    # then
    assert found["wallet"] == CompiledSQL(
        'SELECT m.* FROM "orders" AS t LEFT JOIN "wallets" AS m ON m."user_id" = t."user_id" '
        'WHERE t."id" = %s::uuid AND t."count" > %s::bigint',
        ("K", 5),
    )


def test_a_conditional_row_may_be_the_source_of_the_next():
    # given
    declared = (
        "WALLET = Load.when(Order.count > 5, match=Wallet.user_id == Order.user_id)\n"
        "OWNER = Load.when(Wallet.order_id != Wallet.id, match=User.id == Wallet.user_id)"
    )
    # when
    found = reads(
        "order: Order, wallet: Annotated[Wallet | None, WALLET] = INJECTED, "
        "owner: Annotated[User | None, OWNER] = INJECTED",
        {"order": [("id", "K")]},
        before=declared,
    )
    # then
    assert found["owner"] == CompiledSQL(
        'SELECT m."id" FROM "wallets" AS t LEFT JOIN "users" AS m ON m."id" = t."user_id" '
        'WHERE t."user_id" IN (SELECT ti."user_id" FROM "orders" AS ti '
        'WHERE ti."id" = %s::uuid AND ti."count" > %s::bigint) AND t."order_id" <> t."id"',
        ("K", 5),
    )


LIST = "order: Order, items: Annotated[Sequence[Item], LOAD] = INJECTED"
LIST_LOAD = "LOAD = Load.after(items_of).load(Item.allocations)"


def test_a_list_of_refs_is_one_array():
    # when
    found = reads(LIST, {"items": [("id", "K"), ("id", "L")]}, stage=2, before=LIST_LOAD)
    # then
    assert found == {
        "items": CompiledSQL(
            'SELECT t.* FROM "items" AS t WHERE t."id" = ANY(%s::uuid[])', (["K", "L"],)
        ),
        "items.allocations": CompiledSQL(
            'SELECT t.* FROM "allocations" AS t WHERE t."item_id" = ANY(%s::uuid[]) '
            'ORDER BY t."at", t."id"',
            (["K", "L"],),
        ),
    }


def test_refs_by_different_columns_are_one_statement():
    # when
    found = reads(
        "order: Order, others: Annotated[Sequence[Order], LOAD] = INJECTED",
        {"others": [("id", "K"), ("number", 7), ("id", "L")]},
        stage=2,
        before="def others_of(order: Order) -> list[Order]:\n    return []\n\n"
        "LOAD = Load.after(others_of)",
    )
    # then
    assert found["others"] == CompiledSQL(
        'SELECT t.* FROM "orders" AS t '
        'WHERE (t."id" = ANY(%s::uuid[]) OR t."number" = ANY(%s::bigint[]))',
        (["K", "L"], [7]),
    )


def test_a_row_set_is_its_predicate_by_key_and_its_relations_follow_in_the_stage():
    # when
    found = row_set_reads(
        "Item.where(Item.order_id == key(1), Item.count.in_(*[]), Item.note.is_null())",
        ".load(Item.allocations)",
    )
    # then
    where = '"order_id" = %s::uuid AND {0}."count" = ANY(%s::bigint[]) AND {0}."note" IS NULL'
    values = (key(1), [])
    assert found == {
        "rows": CompiledSQL(
            f'SELECT t.* FROM "items" AS t WHERE t.{where.format("t")} ORDER BY t."id"', values
        ),
        "rows.allocations": CompiledSQL(
            'SELECT t.* FROM "allocations" AS t WHERE t."item_id" IN (SELECT ti."id" '
            f'FROM "items" AS ti WHERE ti.{where.format("ti")}) ORDER BY t."at", t."id"',
            values,
        ),
    }


def test_a_recursive_load_reads_one_step_more_than_allowed():
    # when
    found = reads(
        "user: User, roles: Annotated[Sequence[Role], LOAD] = INJECTED",
        {"user": [("id", "K")]},
        before="LOAD = Load.recursive(start=User.roles, via=Role.parent, max_depth=3)",
    )
    # then
    assert found["roles"] == CompiledSQL(
        "WITH RECURSIVE walk (id, steps) AS ("
        'SELECT t."id", 0 FROM "roles" AS t WHERE t."user_id" = %s::uuid UNION '
        'SELECT n."id", walk.steps + 1 FROM walk JOIN "roles" AS p ON p."id" = walk.id '
        'JOIN "roles" AS n ON n."id" = p."parent_id" WHERE walk.steps < 4), '
        "found (id, steps) AS (SELECT id, min(steps) FROM walk GROUP BY id) "
        'SELECT found.steps, t.* FROM found JOIN "roles" AS t ON t."id" = found.id '
        'ORDER BY found.steps, t."id"',
        ("K",),
    )


@pytest.mark.parametrize(
    ("tables", "walk", "found"),
    [
        ({"roles": "walk"}, "walk_", "found"),
        ({"users": "found", "items": "found_"}, "walk", "found__"),
    ],
)
def test_a_recursive_load_hides_no_table_of_the_app(tables, walk, found):
    # when
    read = reads(
        "user: User, roles: Annotated[Sequence[Role], LOAD] = INJECTED",
        {"user": [("id", "K")]},
        before="LOAD = Load.recursive(start=User.roles, via=Role.parent, max_depth=3)",
        tables=tables,
    )
    # then
    assert read["roles"].sql.startswith(f"WITH RECURSIVE {walk} (id, steps) AS (")
    assert f"SELECT {found}.steps, " in read["roles"].sql
    assert f"FROM {walk} GROUP BY id" in read["roles"].sql


@pytest.mark.parametrize(
    ("parameters", "before", "stage"),
    [
        ("order: Annotated[Order | None, Load(Order.items)]", "", 1),
        (LIST, LIST_LOAD, 2),
        (
            "order: Order | None, wallet: Annotated[Wallet | None, LOAD] = INJECTED",
            "LOAD = Load.when(Order.count > 5, match=Wallet.user_id == Order.user_id)",
            1,
        ),
    ],
)
def test_no_ref_reads_nothing(parameters: str, before: str, stage: int):
    # when / then
    assert reads(parameters, {}, stage=stage, before=before) == {}


# --------------------------------------------------------------------------- the cache


def test_the_same_shape_is_compiled_once_and_binds_the_values_at_hand():
    # given
    shop = sealed_shop("order: Annotated[Order, Load(Order.items)]")
    first = shop.selects({"order": [("id", "K")]})[1].node
    second = shop.selects({"order": [("id", "L")]})[1].node
    # when
    one, other = shop.compiler.read(first), shop.compiler.read(second)
    # then
    assert one.sql is other.sql
    assert (one.params, other.params) == (("K",), ("L",))


def test_a_compiler_that_takes_another_number_of_values_is_a_bug_that_shows():
    # when / then
    with pytest.raises(TypeError, match="SelectRows was compiled with 2 values and has 1"):
        GreedyCompiler(ODD).read(
            SelectRows(Odd, Compare("eq", ColumnRef(Odd, "Select"), Param(1)), ())
        )


def test_one_value_object_used_twice_does_not_bind_the_next_values_twice():
    # given
    ref, shared = ColumnRef(Odd, "Select"), Param(1)
    compiler = odd_compiler()
    twice = And((Compare("ne", ref, shared), Compare("ne", ref, shared)))
    apart = And((Compare("ne", ref, Param(2)), Compare("ne", ref, Param(3))))
    # when
    compiler.read(SelectRows(Odd, twice, ()))
    # then
    assert compiler.read(SelectRows(Odd, apart, ())).params == (2, 3)
