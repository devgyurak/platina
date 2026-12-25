"""Templates and their copies (#27)."""

import pytest

from platina import DatabaseError
from platina.testing.databases import template
from tests.support.database import create_items, database_exists, execute, fetch_plain, server_dsn

ROWS = "SELECT id, qty FROM items"


def test_each_copy_starts_as_the_template_and_is_dropped():
    # when
    with template(server_dsn(), create_items) as made:
        with made.copy() as first:
            execute(first, "DELETE FROM items")
        with made.copy() as second:
            rows = fetch_plain(second, ROWS)
    # then
    assert rows == [(1, 1)]
    assert (database_exists(first), database_exists(second)) == (False, False)


def test_a_filling_that_fails_leaves_nothing():
    # given
    seen = []

    def broken(dsn):
        seen.append(dsn)
        raise LookupError("mine")

    # when
    with pytest.raises(LookupError), template(server_dsn(), broken):
        pass
    # then
    assert len(seen) == 1
    assert not database_exists(seen[0])


@pytest.mark.parametrize(
    ("server", "message"),
    [
        ("host=localhost port=1", "refused"),
        (f"{server_dsn()}?options=-cdefault_transaction_read_only%3Don", "read-only"),
    ],
)
def test_a_server_that_cannot_be_used_says_why(server, message):
    # when / then
    with pytest.raises(DatabaseError, match=message), template(server, create_items):
        pass


@pytest.mark.thread_unsafe(reason="changes the environment")
def test_without_a_server_the_error_says_where_to_name_one(monkeypatch):
    # given
    monkeypatch.setenv("PGHOST", "127.0.0.1")
    monkeypatch.setenv("PGPORT", "1")
    # when / then
    with pytest.raises(DatabaseError) as unnamed, template("", print):
        pass
    with pytest.raises(DatabaseError) as named, template("port=1", print):
        pass
    assert "PLATINA_TEST_DSN" in str(unnamed.value.hint)
    assert named.value.hint is None
