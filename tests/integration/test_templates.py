"""The databases that tests are given (#20, design section 11.5)."""

import pytest

from tests.support.database import Templates, database_exists, execute, fetch_plain, server_dsn

FILLED: list[str] = []


def fill(dsn: str) -> None:
    FILLED.append(dsn)
    execute(dsn, "CREATE TABLE notes (id int PRIMARY KEY)", "INSERT INTO notes VALUES (1)")


@pytest.fixture
def own():
    FILLED.clear()
    with Templates(server_dsn()) as opened:
        yield opened


def test_every_copy_starts_from_the_rows_of_the_template(own):
    # given
    with own.copy(fill) as first:
        execute(first, "INSERT INTO notes VALUES (2)")
    # when
    with own.copy(fill) as second:
        found = fetch_plain(second, "SELECT id FROM notes")
    # then
    assert found == [(1,)]
    assert len(FILLED) == 1


def test_a_copy_goes_with_its_test_and_the_template_with_the_session():
    # given
    FILLED.clear()
    # when
    with Templates(server_dsn()) as opened:
        with opened.copy(fill) as copied:
            pass
        before = database_exists(copied), database_exists(FILLED[0])
    # then
    assert before == (False, True)
    assert not database_exists(FILLED[0])
