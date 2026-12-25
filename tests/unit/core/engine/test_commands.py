"""What a command says about the deadline, and how the remaining time is bound (ADR-0008)."""

from datetime import timedelta

import pytest

from platina.core.engine.commands import (
    CommitBatch,
    FreshLsn,
    Pipeline,
    ResolveClaim,
    Rollback,
    Sleep,
    with_budget,
)
from platina.core.engine.dialect import CompiledSQL, RemainingMs
from platina.core.schema.entities import EntityMap
from platina.sql.dialects.postgresql.compiler import PostgresCompiler


@pytest.mark.parametrize(
    ("command", "bounded"),
    [
        (Pipeline(()), True),
        (CommitBatch(()), True),
        (Sleep(1.0), True),
        (Sleep(1.0, bounded=False), False),
        (Rollback(()), False),
        (ResolveClaim(()), False),
        (FreshLsn(()), False),
    ],
)
def test_the_deadline_applies_to_what_can_still_be_given_up(command, bounded):
    # when / then
    assert command.bounded is bounded


@pytest.mark.parametrize(
    ("remaining", "bound"),
    [
        (timedelta(seconds=2), "2000"),
        (timedelta(milliseconds=2), "2"),
        (timedelta(microseconds=1001), "2"),
        (timedelta(microseconds=1), "1"),
        (timedelta(0), "1"),
        (timedelta(seconds=-5), "1"),
    ],
)
def test_the_remaining_time_is_rounded_up_and_never_zero(remaining, bound):
    # given
    other = CompiledSQL("SELECT %s", ("x",))
    budget = CompiledSQL("SET %s", (RemainingMs.REMAINING_MS,))
    # when
    statements = with_budget((other, budget), remaining)
    # then
    assert statements == (other, CompiledSQL("SET %s", (bound,)))


def test_the_time_left_goes_into_the_text_of_a_statement_without_parameters():
    # given
    limit = PostgresCompiler(EntityMap(())).budget_of_a_wait()
    # when / then
    assert with_budget([limit], timedelta(milliseconds=1500)) == (
        CompiledSQL("SET LOCAL statement_timeout = 1500"),
    )
