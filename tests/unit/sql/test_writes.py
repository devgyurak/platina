"""The SQL of a commit plan's statements (#16, design 10.7)."""

from decimal import Decimal

import pytest

from platina import emit, insert
from platina.core.engine.dialect import CompiledSQL
from platina.core.planner.commit import InsertRows
from platina.sql.dialects.postgresql.compiler import PostgresCompiler
from tests.market.models import Order
from tests.support.commits import Club, Hall, Member, Node, Team, key, new, plan, row
from tests.support.event_log import ENTITIES, MARKET, appended, greeted, noted, order, seen
from tests.support.projections import upserts
from tests.support.sql import (
    ODD,
    compiled_plan,
    deleted,
    odd_compiler,
    part,
    shop_compiler,
    updated,
)


def test_rows_are_inserted_from_one_array_per_column():
    # given
    planned = plan(
        insert(new(lambda: Node(slot=1), 1)), insert(new(lambda: Node(parent_id=None), 2))
    )
    # when / then
    assert compiled_plan(planned) == [
        CompiledSQL(
            'INSERT INTO "nodes" ("id", "parent_id", "slot", "note") SELECT * FROM '
            "unnest(%s::uuid[], %s::uuid[], %s::bigint[], %s::bigint[])",
            ([key(1), key(2)], [None, None], [1, None], [0, 0]),
        )
    ]


def test_rows_are_updated_by_key_and_an_increment_adds_to_the_stored_value():
    # given
    a, b = row(Node, 1), row(Node, 2)
    planned = plan(
        a.set(Node.slot.to(1), Node.note.add(5)), b.set(Node.slot.to(None), Node.note.add(6))
    )
    # when / then
    assert compiled_plan(planned) == [
        CompiledSQL(
            'UPDATE "nodes" AS t SET "slot" = v.c0, "note" = t."note" + v.c1 '
            "FROM unnest(%s::uuid[], %s::bigint[], %s::bigint[]) AS v (k, c0, c1) "
            'WHERE t."id" = v.k',
            ([key(1), key(2)], [1, None], [5, 6]),
        )
    ]


def test_a_version_is_incremented_beside_other_columns():
    # when
    compiled = compiled_plan(plan(row(Team, 1).set(Team.club_id.to(None))))
    # then
    assert compiled == [
        CompiledSQL(
            'UPDATE "teams" AS t SET "club_id" = v.c0, "version" = t."version" + 1 '
            'FROM unnest(%s::uuid[], %s::uuid[]) AS v (k, c0) WHERE t."id" = v.k',
            ([key(1)], [None]),
        )
    ]


def test_a_version_is_incremented_when_only_a_child_was_written():
    # given
    member = row(Member, 2, team_id=key(1))
    # when
    compiled = compiled_plan(plan(row(Team, 1).set(Team.members.update(member, Member.code.to(1)))))
    # then
    assert compiled[0] == CompiledSQL(
        'UPDATE "teams" AS t SET "version" = t."version" + 1 '
        'FROM unnest(%s::uuid[]) AS v (k) WHERE t."id" = v.k',
        ([key(1)],),
    )


def test_a_root_and_what_it_owns_are_deleted_in_one_statement():
    # when / then
    assert compiled_plan(plan(row(Club, 1).delete())) == [
        CompiledSQL(
            'WITH d0 AS (DELETE FROM "halls" WHERE "club_id" = ANY(%s::uuid[])) '
            'DELETE FROM "clubs" WHERE "id" = ANY(%s::uuid[])',
            ([key(1)], [key(1)]),
        )
    ]


def test_a_row_without_a_value_is_filled_by_the_database():
    # given
    counter = ODD.entities[1]
    # when / then
    assert odd_compiler().write(InsertRows(counter, (), ((), ()))) == CompiledSQL(
        'INSERT INTO "counters" SELECT FROM generate_series(1, %s::bigint) RETURNING "id"', (2,)
    )


def test_the_number_of_rows_does_not_change_the_text():
    # given
    compiler = shop_compiler()
    one = plan(row(Node, 1).delete()).statements[0]
    two = plan(row(Node, 2).delete(), row(Node, 3).delete()).statements[0]
    # when
    first, second = compiler.write(one), compiler.write(two)
    # then
    assert first.sql is second.sql
    assert second.params == ([key(2), key(3)],)


def test_two_shapes_of_one_table_are_two_texts():
    # given
    a, compiler = row(Node, 1), shop_compiler()
    planned = plan(a.set(Node.note.to(1))), plan(a.set(Node.note.add(1)))
    # when
    texts = (
        compiler.write(planned[0].statements[0]).sql,
        compiler.write(planned[1].statements[0]).sql,
    )
    # then
    assert texts[0] != texts[1]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (InsertRows(*part(Node, "id"), ((1,),)), InsertRows(*part(Node, "id", "slot"), ((1, 2),))),
        (InsertRows(*part(Node, "id"), ((1,),)), InsertRows(*part(Team, "id"), ((1,),))),
        (deleted(Member, "id"), deleted(Member, "team_id")),
        (deleted(Member, "id"), deleted(Hall, "id")),
        (updated(Member, "code", None), updated(Hall, "code", None)),
        (updated(Team, "club_id", None), updated(Team, "club_id", "version")),
    ],
    ids=[
        "insert-columns",
        "insert-table",
        "delete-column",
        "delete-table",
        "update-table",
        "update-version",
    ],
)
def test_a_statement_never_gets_the_text_of_another_shape(first, second):
    # given
    compiler = shop_compiler()
    # when
    compiler.write(first)
    # then
    assert compiler.write(second).sql == shop_compiler().write(second).sql


def test_an_insert_keeps_the_keys_it_made_for_the_stored_result():
    # given
    counter = ODD.entities[1]
    compiler = odd_compiler()
    # when
    kept = compiler.write(InsertRows(counter, (), ((), ())), keep_keys=1)
    stored = compiler.store_result("caller:1", b"f", '{"value":null}', ["shop.A", "shop.B"])
    # then
    assert kept == CompiledSQL(
        'WITH made (id) AS (INSERT INTO "counters" SELECT FROM generate_series(1, %s::bigint) '
        "RETURNING \"id\"), kept AS MATERIALIZED (SELECT set_config('platina.created_1', "
        "coalesce((SELECT jsonb_agg(id) FROM made), '[]')::text, true) AS keys) "
        "SELECT made.id FROM made, kept WHERE kept.keys IS NOT NULL",
        (2,),
    )
    assert stored == CompiledSQL(
        "INSERT INTO platina_internal.run_result (id, fingerprint, result) VALUES (%s, %s, "
        "jsonb_set(%s::text::jsonb, '{created}', jsonb_build_array("
        "jsonb_build_array(%s::text, current_setting('platina.created_0')::jsonb), "
        "jsonb_build_array(%s::text, current_setting('platina.created_1')::jsonb))))",
        ("caller:1", b"f", '{"value":null}', "shop.A", "shop.B"),
    )


# --------------------------------------------------------------------------- events


def test_events_are_appended_in_their_order():
    # given
    statement = appended(emit(noted(1)), order(1, version=4).set(Order.user_id.to(None)))
    # when / then
    assert PostgresCompiler(ENTITIES).append_events(statement) == CompiledSQL(
        "INSERT INTO platina_internal.event_log "
        "(type, aggregate, aggregate_id, aggregate_version, position, payload) "
        "SELECT e.type, e.aggregate, e.aggregate_id, e.version, e.n - 1, e.payload::jsonb "
        "FROM unnest(%s::text[], %s::text[], %s::text[], %s::bigint[], %s::text[]) "
        "WITH ORDINALITY AS e (type, aggregate, aggregate_id, version, payload, n) ORDER BY e.n",
        (
            ["tests.market.events.OrderNoted"],
            ["tests.market.models.Order"],
            [str(key(1))],
            [5],
            [f'{{"order_id":"{key(1)}","note":"x"}}'],
        ),
    )


def test_roots_without_another_write_are_written_in_the_same_statement():
    # when
    compiled = PostgresCompiler(ENTITIES).append_events(
        appended(emit(noted(1)), emit(greeted(3)), emit(seen(2)))
    )
    # then
    assert compiled.sql.startswith(
        'WITH b0 AS (UPDATE "orders" SET "version" = "version" + 1 WHERE "id" = ANY(%s::uuid[]) '
        'RETURNING "id"::text AS id, "version" AS version), '
        'b1 AS (UPDATE "users" SET "version" = "version" + 1 WHERE "id" = ANY(%s::uuid[]) '
        'RETURNING "id"::text AS id, "version" AS version), '
        "bumped AS (SELECT 0 AS root, id, version FROM b0 "
        "UNION ALL SELECT 1 AS root, id, version FROM b1) INSERT INTO "
    )
    assert compiled.sql.endswith(
        "LEFT JOIN bumped AS b ON b.root = e.root AND b.id = e.aggregate_id ORDER BY e.n"
    )
    assert (compiled.params[:2], compiled.params[5], compiled.params[7]) == (
        ([key(1)], [key(3)]),
        [None, None, 0],
        [0, 1, None],
    )


# --------------------------------------------------------------------------- projections


def test_a_read_model_row_is_inserted_or_added_to():
    # given
    (statement,) = upserts(MARKET, greeted(3), greeted(4))
    # when / then
    assert PostgresCompiler(ENTITIES).write(statement) == CompiledSQL(
        'INSERT INTO "user_spending" AS t '
        '("user_id", "greetings", "total_amount", "total_currency", "payments", "last", "version") '
        "SELECT *, 1 FROM unnest(%s::uuid[], %s::bigint[], %s::numeric[], %s::text[], "
        "%s::bigint[], %s::text[]) "
        'ON CONFLICT ("user_id") DO UPDATE SET "greetings" = t."greetings" + EXCLUDED."greetings", '
        '"version" = t."version" + 1',
        (
            [key(3), key(4)],
            [1, 1],
            [Decimal(0), Decimal(0)],
            ["KRW", "KRW"],
            [0, 0],
            ["nothing", "nothing"],
        ),
    )
