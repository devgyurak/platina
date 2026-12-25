"""The names of ADR-0017 and the text of a ``CHECK``: what users' databases hold, so a change
here is a migration in every one of them (#25)."""

import pytest

from platina import SealError, UsageError
from platina.migrate.metadata import metadata
from platina.sql.dialects.postgresql.ddl import constraints
from tests.support.migrations import (
    SHOP,
    changed,
    check_texts,
    declared,
    named,
    pointing_at_a_user,
)
from tests.support.seal import entity_classes


def test_the_names_do_not_change_between_releases():
    # when
    names = named(SHOP)
    # then
    assert names["users"] == {
        "pk__users",
        "uq__users__email",
        "fk__users__default_address_id",
    }
    assert names["Orders 1.0"] == {
        "pk__Orders 1.0",
        "fk__Orders 1.0__user_id",
        "ix__Orders 1.0__user_id__created_at_desc",
        "ck__Orders 1.0__total_amount__adc4b03a",
    }


def test_the_text_of_a_check_does_not_change_between_releases():
    # when
    texts = check_texts(SHOP)
    # then
    assert texts == [
        """"total_amount" >= '-0.50'::numeric""",
        """"status" = ANY(ARRAY['open', E'it''s \\x3Apaid \\x5C 100\\x25']::text[])""",
        """"ratio" <= '1.5'::double precision""",
        """"ok" = 'true'::boolean""",
        """"day" >= '2020-01-01'::date""",
        """"created_at" >= '2020-01-01T00:00:00+00:00'::timestamptz""",
        """"n" >= "version\"""",
        """"note" IS NOT NULL""",
        """"n" = ANY(ARRAY[]::bigint[])""",
    ]


def test_the_same_instant_in_another_zone_is_the_same_check():
    # given
    seoul = changed(
        SHOP,
        "datetime(2020, 1, 1, tzinfo=UTC)",
        "datetime(2020, 1, 1, 9, tzinfo=timezone(timedelta(hours=9)))",
    ).replace("import UTC,", "import timedelta, timezone, UTC,")
    # when / then
    assert named(seoul) == named(SHOP)


def test_a_long_name_is_cut_and_stays_its_own():
    # given
    long = "é" * 28
    source = (
        SHOP
        + f'''

class First(Entity, table="{long}_first"):
    id: Col[Id[First]] = pk()


class Second(Entity, table="{long}_second"):
    id: Col[Id[Second]] = pk()
'''
    )
    # when
    first, second = named(source)[f"{long}_first"], named(source)[f"{long}_second"]
    # then
    assert first.isdisjoint(second)
    assert set(map(len, map(str.encode, first | second))) <= {62, 63}


def test_two_indexes_that_would_share_a_name_are_refused():
    # given
    indexes = "Index(lambda: (Order.created_at_desc,)), Index(lambda: (Order.created_at.desc(),)))"
    source = changed(
        SHOP, "Index(lambda: (Order.user_id, Order.created_at.desc())),)", indexes
    ).replace("    n: Col[int]\n", "    n: Col[int]\n    created_at_desc: Col[int]\n")
    # when / then
    with pytest.raises(UsageError, match=r"ix__Orders 1\.0__created_at_desc"):
        metadata(declared(source))


@pytest.mark.parametrize(
    ("first", "second", "name"),
    [
        (("a", "b__c"), ("a__b", "c"), "fk__a__b__c"),
        (("a", "b"), ("pk__a", "c"), "pk__a"),
    ],
    ids=["foreign-keys", "a-table-and-an-index"],
)
def test_two_tables_or_constraints_that_would_share_a_name_are_refused(first, second, name):
    # given
    source = SHOP + pointing_at_a_user("A", *first) + pointing_at_a_user("B", *second)
    # when / then
    with pytest.raises(UsageError, match=f"would have the name {name}: one of A and one of B"):
        metadata(declared(source))


def test_a_nul_in_a_check_is_refused():
    # given
    source = changed(SHOP, "Order.n >= Order.version", 'Order.note == "a\\0b"')
    # when / then: where the condition is written
    with pytest.raises(SealError, match="NUL"):
        metadata(declared(source))


def test_a_constraint_leads_back_to_its_entity_and_field():
    # given
    entities = declared(SHOP)
    user, _, order, _ = entity_classes(entities)
    # when
    found = constraints(entities)
    # then
    assert found["pk__users"] == (user, "id")
    assert found["uq__users__email"] == (user, "email")
    assert found["fk__Orders 1.0__user_id"] == (order, "user_id")
    assert found["ck__Orders 1.0__total_amount__adc4b03a"] == (order, None)
