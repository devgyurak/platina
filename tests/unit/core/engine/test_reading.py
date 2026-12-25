"""The engine of one query, reply by reply (#24, design 4.6)."""

from datetime import timedelta

import pytest

from platina import DatabaseError, RunTimeout, UsageError, dto
from platina.core.engine.commands import (
    ConnectionLost,
    DeadlineReached,
    Pipeline,
    Ran,
    Result,
    StatementFailed,
)
from platina.core.engine.dialect import CompiledSQL
from platina.core.model.dto import row_shape
from tests.support.queries import answered, asked, ready
from tests.support.replay import error_of

SELECT = CompiledSQL("SELECT 1")
SECOND = timedelta(seconds=1)


@dto
class Number:
    n: int


QUERY = ready(row_shape(Number), SELECT)
ROWS = Result("SELECT 1", [(1,), (2,)], (("n", 20),))
DONE = Result("BEGIN")


def test_a_query_of_its_own_is_one_transaction():
    # when
    command = asked(QUERY, begin="statement", commit=True, budget=None)
    # then
    assert command == Pipeline(
        (
            CompiledSQL("BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY"),
            SELECT,
            CompiledSQL("COMMIT"),
        )
    )


def test_a_later_query_of_a_read_is_its_statement_and_the_budget():
    # when
    command = asked(QUERY, begin=None, commit=False, budget=SECOND)
    # then
    assert (len(command.statements), command.statements[1]) == (2, SELECT)


def test_the_rows_are_read_from_the_statement_of_the_query():
    # when
    found = answered(QUERY, Ran((DONE, DONE, ROWS, DONE)), budget=SECOND)
    # then
    assert found == [Number(n=1), Number(n=2)]


def test_rows_that_python_cannot_hold_are_an_error():
    # given
    unreadable = Result("SELECT 1", error_of("22008"), (("n", 20),))
    # when / then
    with pytest.raises(DatabaseError):
        answered(QUERY, Ran((DONE, unreadable, DONE)))


@pytest.mark.parametrize(
    "reply",
    [
        DeadlineReached(),
        StatementFailed((DONE,), error_of("57014")),
        StatementFailed((DONE,), error_of("22012"), deadline_passed=True),
    ],
)
def test_the_end_of_the_budget_is_a_run_timeout(reply):
    # when / then
    with pytest.raises(RunTimeout, match="the query's budget of 1s ran out") as caught:
        answered(QUERY, reply, budget=SECOND)
    assert (caught.value.usecase, caught.value.stage) == ("shop.orders", "load")


@pytest.mark.parametrize(
    "reply",
    [
        StatementFailed((DONE,), error_of("57014")),
        StatementFailed((DONE,), error_of("42P01")),
        # not tried again: each could leave an entry on the server (spike 0015)
        StatementFailed((DONE,), error_of("53200"), source_file="predicate.c"),
        ConnectionLost((), error_of("08006")),
    ],
)
def test_without_a_budget_every_failure_is_the_databases(reply):
    # when
    with pytest.raises(DatabaseError) as caught:
        answered(QUERY, reply)
    # then
    assert caught.value is reply.error


def test_a_misfit_names_the_query():
    # when / then
    with pytest.raises(UsageError, match="takes bigint") as caught:
        answered(QUERY, Ran((DONE, Result("SELECT 0", (), (("n", 25),)), DONE)))
    assert caught.value.usecase == "shop.orders"
