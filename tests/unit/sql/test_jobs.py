"""The SQL of the job pipeline (#32, ADR-0021)."""

from datetime import timedelta

import pytest

from platina.core.engine.dialect import CompiledSQL, NewJob
from tests.support.jobs import DIALECT, JOB

HELD = "WHERE seq = %s AND attempts = %s AND done_at IS NULL AND dead_at IS NULL"


def test_jobs_are_added_in_one_statement_that_reads_nothing():
    # when / then
    assert DIALECT.add_jobs([NewJob("shop.pay", "{}"), NewJob("shop.tell", "[]")]) == CompiledSQL(
        "INSERT INTO platina_internal.job (handler, payload) SELECT j.handler, j.payload::jsonb "
        "FROM unnest(%s::text[], %s::text[]) WITH ORDINALITY AS j (handler, payload, n) "
        "ORDER BY j.n",
        (["shop.pay", "shop.tell"], ["{}", "[]"]),
    )


def test_a_take_skips_the_jobs_behind_one_that_is_not_done():
    # when
    _, resting, taken, _ = DIALECT.take_jobs(["shop.pay"], 5, timedelta(seconds=90), keyed=True)
    # then
    assert (
        "j.seq = (SELECT e.seq FROM platina_internal.job AS e WHERE e.done_at IS NULL "
        "AND e.key IS NOT NULL AND (e.handler, e.key) >= (j.handler, j.key) "
        "ORDER BY e.handler, e.key, e.seq LIMIT 1)"
    ) in taken.sql
    assert "FOR UPDATE OF j SKIP LOCKED" in taken.sql
    assert taken.params == (["shop.pay"], 200, 5, 5, timedelta(seconds=90))
    assert "FOR SHARE SKIP LOCKED" in resting.sql
    assert "FOR UPDATE OF j SKIP LOCKED" in resting.sql
    assert resting.params == ("shop.pay",)


def test_the_use_cases_of_then_have_no_order_so_none_rests():
    # when / then
    assert len(DIALECT.take_jobs(["shop.pay"], 5, timedelta(seconds=90), keyed=False)) == 3


@pytest.mark.parametrize(
    ("statement", "params"),
    [
        (DIALECT.postpone_job(JOB, timedelta(1), "no", counts=True), (timedelta(1), "no", 1, 7, 1)),
        (DIALECT.postpone_job(JOB, timedelta(1), "no", counts=False), (timedelta(1), "no", 7, 1)),
        (DIALECT.bury_job(JOB, "no"), ("no", 1, 7, 1)),
        (DIALECT.release_job(JOB), (7, 1)),
    ],
)
def test_only_the_worker_that_has_the_job_puts_it_off(statement, params):
    # when / then
    assert statement.sql.endswith(HELD)
    assert statement.params == params


def test_any_worker_may_say_that_a_job_is_done():
    # when
    statement, _ = DIALECT.end_job(JOB)
    # then
    assert statement.sql.endswith("WHERE seq = %s AND done_at IS NULL")
    assert statement.params == (7,)


def test_a_job_of_then_has_no_key_and_wakes_nothing():
    # when / then
    assert len(DIALECT.end_job(JOB._replace(event=None))) == 1
