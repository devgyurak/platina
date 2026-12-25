"""The SQL of a commit plan's statements (#16, design 10.7)."""

import pytest

from platina import insert
from platina.core.engine.dialect import CompiledSQL
from platina.core.planner.commit import InsertRows
from tests.support.commits import Club, Hall, Member, Node, Team, key, new, plan, row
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
