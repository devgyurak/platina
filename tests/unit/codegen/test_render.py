"""The module ``platina gen`` writes, and when it is out of date (#24, ADR-0019)."""

import pytest

from platina import UsageError
from platina.codegen import check
from platina.codegen.packages import QueryPackage
from platina.codegen.render import digest, is_generated, written_digest
from platina.core.schema.entities import EntityMap
from tests.support.codegen import (
    INT,
    INTS,
    JSON,
    LOCAL,
    MOOD,
    TEXT,
    constants,
    generated,
    market_entities,
    parsed,
    twice,
)
from tests.support.migrations import declared

CAPITALS = """
from platina import Col, Entity, pk


class Code(Entity, table="Codes"):
    id: Col[int] = pk(generated="identity")
"""


def test_the_committed_module_of_the_market_is_up_to_date():
    # when / then
    assert check(["tests.market"], market_entities()) == "the generated queries are up to date\n"


@pytest.mark.parametrize(
    "sql", ["SELECT '\\' AS \"n\"", "SELECT '{x}' AS n", 'SELECT """", 1 AS "n"', "SELECT '%' AS n"]
)
def test_any_sql_stays_what_it_was_inside_the_t_string(tmp_path, sql):
    # when / then
    assert sql in constants(generated(tmp_path, sql, {"n": TEXT}))


def test_an_enum_of_the_database_takes_a_text_and_an_array_a_sequence(tmp_path):
    # when
    text = generated(
        tmp_path, "SELECT m FROM t WHERE m = :m AND n = ANY(:ns)", {"m": TEXT}, [MOOD, INTS]
    )
    # then
    assert "def q(*, m: str, ns: _Sequence[int]) -> _platina.Query[QRow]:" in text
    assert "WHERE m = {m}::mood AND n = ANY({ns}::bigint[])" in text


@pytest.mark.parametrize(
    ("columns", "parameters", "message"),
    [
        ({}, [], "it gives no rows"),
        ({"?column?": INT}, [], "is not a name for a field: it is not a name in Python"),
        ({"\ufb01eld": INT}, [], "is not a name for a field: it is another name in Python"),
        ({"str": INT}, [], "'str' is not a name for a field: it is a class that the module uses"),
        ({"class": INT}, [], "'class' is not a name for a field: it is a keyword of Python"),
        ({"_uuid": INT}, [], "'_uuid' is not a name for a field: it begins with `_`"),
        ({"m": MOOD}, [], r"the column m has the type mood, an enum of the database(.|\n)*::text"),
        ({"n": JSON}, [], "the column n has the type jsonb, which Platina has no class for"),
        ({"n": LOCAL}, [], "the column n has the type timestamp without time zone"),
        ({"n": INTS}, [], r"the column n has the type bigint\[\]"),
    ],
)
def test_a_query_that_no_class_fits_is_refused(tmp_path, columns, parameters, message):
    # when / then
    with pytest.raises(UsageError, match=message) as caught:
        generated(tmp_path, "SELECT 1", columns, parameters)
    assert "a.sql:1" in str(caught.value)


def test_two_columns_of_one_name_and_an_unknown_not_null_are_refused(tmp_path):
    # when / then
    with pytest.raises(UsageError, match="two columns have the name n"):
        twice(tmp_path, INT)
    with pytest.raises(UsageError, match="no column is named m"):
        generated(tmp_path, "-- not null: m\nSELECT 1 AS n", {"n": INT})


def test_a_parameter_without_a_class_or_with_the_name_of_the_rows_is_refused(tmp_path):
    # when / then
    with pytest.raises(UsageError, match=":x has the type jsonb"):
        generated(tmp_path, "SELECT :x AS n", {"n": INT}, [JSON])
    with pytest.raises(UsageError, match=":QRow has the name of the query's class of rows"):
        generated(tmp_path, "SELECT :QRow AS n", {"n": INT}, [INT])


@pytest.mark.parametrize("name", [r"a\N.sql", 'a""".sql', "a'\".sql", "a\n.sql"])
def test_a_file_of_any_name_is_named_in_the_module(tmp_path, name):
    # when
    text = generated(tmp_path, "SELECT 1 AS n", {"n": INT}, name=name)
    # then
    assert f"``queries/{name}``" in constants(text)


@pytest.mark.parametrize(
    ("old", "new", "known"),
    [("", "", True), ("m: str", "m: int", False), ("# fmt: off", "# fmt: on", False)],
)
def test_a_module_that_was_edited_says_no_longer_what_it_follows_from(tmp_path, old, new, known):
    # given
    text = generated(tmp_path, "SELECT m FROM t WHERE m = :m", {"m": TEXT}, [TEXT])
    # when
    edited = text.replace(old, new, 1)
    # then
    assert is_generated(edited)
    assert (written_digest(edited) is not None) == known


def test_the_text_of_a_user_follows_from_nothing():
    # when / then
    assert not is_generated("MINE = 1\n")
    assert written_digest("MINE = 1\n") is None


def test_a_module_follows_from_the_names_of_its_files_and_from_a_table_in_capitals(tmp_path):
    # given
    package, entities = QueryPackage("shop", tmp_path), declared(CAPITALS)
    text = "-- name: q\nSELECT 1 AS n FROM codes"
    # when
    first = digest(package, parsed(tmp_path, text), entities)
    renamed = digest(package, parsed(tmp_path, text, name="b.sql"), entities)
    unknown = digest(package, parsed(tmp_path, text), EntityMap(()))
    # then
    assert len({first, renamed, unknown}) == 3


@pytest.mark.parametrize(
    ("sql", "follows"),
    [("FROM users", True), ("FROM Users", True), ('FROM "USERS"', True), ("FROM others", False)],
)
def test_a_module_follows_from_the_tables_its_sql_names_in_any_case(tmp_path, sql, follows):
    # given
    queries = parsed(tmp_path, f"-- name: q\nSELECT 1 AS n {sql}")
    package = QueryPackage("shop", tmp_path)
    # when
    known = digest(package, queries, market_entities())
    unknown = digest(package, queries, EntityMap(()))
    # then
    assert (known != unknown) == follows
