"""``.sql`` files as queries (#24, design 4.9)."""

import pytest

from platina import UsageError
from tests.support.codegen import parsed


def test_a_file_holds_several_queries_and_says_what_a_database_does_not(tmp_path):
    # when
    first, second = parsed(
        tmp_path,
        "-- the orders\n\n-- name: a_b\n-- NOT NULL: x, y\n-- optional: z\n"
        "SELECT :z AS x, :w AS y, :z;\n\n-- name: c\nSELECT 1 -- one\n",
    )
    # then
    assert (first.name, first.line, first.names) == ("a_b", 3, ("z", "w"))
    assert (first.not_null, first.optional) == ({"x", "y"}, {"z"})
    assert first.numbered() == "SELECT $1 AS x, $2 AS y, $1"
    assert (second.name, second.numbered()) == ("c", "SELECT 1 -- one")


@pytest.mark.parametrize(
    "text",
    [
        "SELECT ':a'",
        "SELECT 'it''s :a'",
        r"SELECT E'\' :a'",
        'SELECT 1 AS ":a"',
        "SELECT $$ :a $$",
        "SELECT $t$ $$ :a $t$",
        "SELECT $\u2192x$ :a $\u2192x$",
        "SELECT $\u0661$ :a $\u0661$",
        "SELECT $\N{LATIN SMALL LETTER E WITH ACUTE}t$ :a $\N{LATIN SMALL LETTER E WITH ACUTE}t$",
        "SELECT 1 -- :a",
        "SELECT 1 /* /* :a */ :a */",
        "SELECT '1'::int",
        "SELECT (ARRAY[1, 2])[1:2]",
        "SELECT f(x := 1)",
    ],
)
def test_what_only_looks_like_a_parameter_is_text(tmp_path, text):
    # when
    (found,) = parsed(tmp_path, f"-- name: q\n{text}")
    # then
    assert (found.texts, found.parameters) == ((text,), ())


def test_what_only_looks_like_a_directive_is_text(tmp_path):
    # given
    text = "SELECT 'a\n-- not null: x\nb' AS x /*\n-- name: other\n*/ -- optional: x"
    # when
    (found,) = parsed(tmp_path, f"-- name: q\n{text}")
    # then
    assert (found.texts, found.not_null, found.optional) == ((text,), frozenset(), frozenset())


def test_a_slice_between_names_needs_a_space_after_the_colon(tmp_path):
    # when
    (found,) = parsed(tmp_path, "-- name: q\nSELECT a[low : high], a[:low : :high]")
    # then
    assert found.numbered() == "SELECT a[low : high], a[$1 : $2]"


@pytest.mark.parametrize(
    ("text", "numbered"),
    [
        ("SELECT :a::text", "SELECT $1::text"),
        ("SELECT ':a' || :a || $$:a$$", "SELECT ':a' || $1 || $$:a$$"),
        ("SELECT -:a, :b", "SELECT -$1, $2"),
        ("SELECT a$$b, :a, c$$d", "SELECT a$$b, $1, c$$d"),
        (r"SELECT x LIKE'\' OR :a LIKE'b'", r"SELECT x LIKE'\' OR $1 LIKE'b'"),
        ("SELECT 1 /* x */ + :a -- y\n+ :a", "SELECT 1 /* x */ + $1 -- y\n+ $1"),
    ],
)
def test_a_parameter_is_found_beside_them(tmp_path, text, numbered):
    # when
    (found,) = parsed(tmp_path, f"-- name: q\n{text}")
    # then
    assert found.numbered() == numbered


def test_the_mark_that_an_editor_begins_a_file_with_is_no_sql(tmp_path):
    # when
    (found,) = parsed(tmp_path, "\N{BYTE ORDER MARK}-- name: q\nSELECT 1")
    # then
    assert found.texts == ("SELECT 1",)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "SQL that belongs to no query"),
        ("SELECT 1", "SQL that belongs to no query"),
        ("SELECT 1;\n-- name: q\nSELECT 2", "SQL that belongs to no query"),
        ("-- name: q\nSELECT 'a\0'", "a NUL character"),
        ("-- name: Q\nSELECT 1", "'Q' is not a name for a query: it has more than small letters"),
        ("-- name: class\nSELECT 1", "'class' is not a name .* is a keyword of Python"),
        ("-- name: int\nSELECT 1", "'int' is not a name .* is a class that the module uses"),
        ("-- name: q\n-- nothing\n;", "there is no SQL under the name"),
        ("-- name: q\nSELECT $1", r"\$1 is a parameter without a name"),
        ("-- name: q\nSELECT :from", ":from is not a name for a parameter"),
        ("-- name: q\nSELECT :_platina", ":_platina is not a name .* begins with `_`"),
        ("-- name: q\n-- optional: a\nSELECT :b", "no parameter is named a"),
    ],
)
def test_a_file_that_is_no_list_of_queries_is_refused(tmp_path, text, message):
    # when / then
    with pytest.raises(UsageError, match=message) as caught:
        parsed(tmp_path, text)
    assert "a.sql:" in str(caught.value)
