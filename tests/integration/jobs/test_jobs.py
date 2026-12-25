"""``then`` and ``@process`` through ``App`` on PostgreSQL (#32, design 4.10, 8.4, ADR-0021)."""

from datetime import timedelta
from typing import cast

import pytest

from platina import (
    ConsumerStopped,
    DatabaseError,
    Id,
    NotFound,
    PlatinaError,
    RunTimeout,
    UsageError,
)
from platina.core.engine.jobs import Ended
from platina.migrate import dead_jobs, expire_jobs, retry_job, skip_job
from tests.bank.models import AlreadyEnded, Payment, State, TooEarly
from tests.bank.usecases import ask_again, confirm, receipts, refuse, see, settle, settle_later
from tests.support.bank import APPROVE, RECEIPT, TELL, FakeBank
from tests.support.commits import key
from tests.support.jobs import unreachable

UNKNOWN = cast("Id[Payment]", key(99))
SETTLE = "tests.bank.usecases.settle"
CONFIRMED, REFUSED, REQUESTED = State.CONFIRMED, State.REFUSED, State.REQUESTED


def test_an_event_leads_to_a_call_a_use_case_and_what_follows_it(shop):
    # given
    shop.bank.answers = ["ok", None]
    first, second = shop.request(5, 7)
    # when
    ended = shop.catch_up()
    again = shop.catch_up()
    # then
    assert ended is again is None
    assert shop.states() == {5: CONFIRMED, 7: REFUSED}
    assert shop.receipts() == ["paid 5 confirmed"]
    assert shop.mailer.sent == [(first, CONFIRMED), (second, REFUSED)]
    assert shop.bank.amounts() == [5, 7]
    assert len(shop.bank.keys()) == 2


def test_a_run_that_fails_leaves_nothing_to_do(shop):
    # given
    (payment,) = shop.request(5)
    shop.catch_up()
    before = shop.jobs(RECEIPT)
    # when
    with pytest.raises(AlreadyEnded):
        shop.run(confirm.bind(payment=Payment.ref(payment), approval="twice"))
    # then
    assert shop.jobs(RECEIPT) == before == ["done"]


def test_a_handler_that_fails_is_called_again_with_the_same_key(shop):
    # given
    shop.bank.answers = [ConnectionError("away")]
    shop.request(5)
    # when
    ended = shop.catch_up()
    waiting = shop.jobs(APPROVE)
    shop.due_now()
    again = shop.catch_up()
    # then
    assert isinstance(ended, ConnectionError)
    assert again is None
    assert waiting == ["waiting"]
    assert len(shop.bank.calls) == 2
    assert len(shop.bank.keys()) == 1
    assert shop.states() == {5: CONFIRMED}
    assert shop.recorder.endings(APPROVE) == ["later", "done"]


def test_a_handler_that_takes_too_long_is_cut_off_and_called_again(shop):
    # given
    shop.bank.answers = [30.0]
    shop.request(5)
    # when
    ended = shop.catch_up()
    # then
    assert isinstance(ended, TimeoutError)
    assert shop.jobs(APPROVE) == ["waiting"]


def test_the_later_events_of_an_aggregate_wait_and_the_others_go_on(shop):
    # given
    shop.bank.answers = [ConnectionError("away"), "ok"]
    first, _ = shop.request(1, 2)
    shop.run(ask_again.bind(payment=Payment.ref(first), amount=3))
    # when
    shop.catch_up()
    then = shop.bank.amounts()
    shop.due_now()
    shop.catch_up()
    # then
    assert then == [1, 2]
    assert shop.bank.amounts() == [1, 2, 1, 3]


def test_a_dead_job_blocks_its_aggregate_until_it_is_tried_again(shop):
    # given
    shop.bank.answers = [UsageError("a mistake"), "ok"]
    first, _ = shop.request(1, 2)
    shop.run(ask_again.bind(payment=Payment.ref(first), amount=3))
    shop.catch_up()
    (dead,) = dead_jobs(shop.dsn)
    counted = shop.counted(APPROVE)
    # when
    retry_job(shop.dsn, dead.job, reason="corrected")
    shop.catch_up()
    # then
    assert (dead.handler, dead.failures, dead.error) == (APPROVE, 1, "UsageError: a mistake")
    assert (counted.waiting, counted.dead, counted.blocked_keys, counted.blocked) == (1, 1, 1, 1)
    assert shop.bank.amounts() == [1, 2, 1, 3]
    assert shop.history()[0][0]["did"] == "retried"
    assert shop.history()[0][0]["why"] == "corrected"
    assert shop.history()[0][0]["error"] == "UsageError: a mistake"


def test_a_dead_job_that_is_skipped_lets_the_next_one_go(shop):
    # given
    shop.bank.answers = [UsageError("a mistake")]
    (first,) = shop.request(1)
    shop.run(ask_again.bind(payment=Payment.ref(first), amount=3))
    shop.catch_up()
    (dead,) = dead_jobs(shop.dsn)
    # when
    skip_job(shop.dsn, dead.job, reason="paid in cash")
    shop.catch_up()
    # then
    assert shop.bank.amounts() == [1, 3]
    assert shop.jobs(APPROVE) == ["done", "done"]
    assert dead_jobs(shop.dsn) == ()


@pytest.mark.parametrize(("decide", "calls"), [(retry_job, [0, 0]), (skip_job, [0])])
def test_many_jobs_behind_a_dead_one_are_put_aside_and_come_back_in_order(shop, decide, calls):
    # given
    shop.bank.answers = [UsageError("a mistake")]
    shop.requests_of_one_payment(80)
    shop.catch_up()
    aside = shop.waits()
    (dead,) = dead_jobs(shop.dsn)
    # when
    decide(shop.dsn, dead.job, reason="so")
    shop.catch_up()
    # then
    assert (len(aside), {*map(round, aside)}) == (80, {60})
    assert shop.bank.amounts() == [*calls, *range(1, 81)]
    assert shop.waits() == []


def test_few_jobs_that_wait_stay_where_they_are(shop):
    # given
    shop.bank.answers = [UsageError("a mistake")]
    shop.requests_of_one_payment(20)
    # when
    shop.catch_up()
    # then
    assert shop.waits() == []


def test_a_job_behind_many_that_wait_is_taken_in_the_same_pass(shop):
    # given: more than a take looks at
    shop.bank.answers = [UsageError("a mistake")]
    shop.requests_of_one_payment(450)
    shop.request(7)
    # when
    shop.catch_up()
    # then
    assert shop.bank.amounts() == [0, 7]


def test_many_jobs_of_one_key_are_done_in_order_by_several_workers(shop):
    # given
    shop.requests_of_one_payment(120)
    # when
    with shop.working(*shop.other_apps(3)):
        shop.until(APPROVE, ["done"] * 121)
    # then
    assert shop.bank.amounts() == [*range(121)]


@pytest.mark.parametrize("ending", ["done", "skipped"])
def test_a_job_that_is_put_aside_while_the_first_one_ends_is_woken(shop, ending):
    # given
    shop.jobs_of_one_key(80, dead=ending == "skipped")
    # when: the end of the first job waits for the transaction that puts the others aside
    with shop.while_put_aside():
        ended = shop.end_first(ending)
    ended.result(20)
    # then
    assert shop.next_job() == 2


@pytest.mark.parametrize("ending", ["done", "skipped"])
def test_nothing_is_put_aside_behind_a_job_that_is_ending(shop, ending):
    # given
    shop.jobs_of_one_key(80, dead=ending == "skipped")
    # when
    aside = shop.put_aside_beside_the_end_of_the_first(ending)
    # then
    assert (aside, shop.next_job()) == (0, 2)


def test_no_statement_walks_past_the_done_jobs(shop):
    # given: one key has most of the jobs, where PostgreSQL would choose the primary key
    shop.jobs_of_one_key(3_000, done=30_000)
    # when
    plans = shop.plans_of_a_take()
    # then
    assert "job_order" in plans
    assert "job_pkey on job e" not in plans
    assert "Seq Scan on job" not in plans


def test_the_queue_is_not_read_for_each_job_with_statistics_of_an_empty_one(shop):
    # given: what PostgreSQL knows of the table is from before the jobs came
    shop.analyzed_when_only_done(30_000)
    shop.jobs_of_one_key(3_000)
    # when
    plans = shop.plans_of_a_take(analyze=False)
    # then: only the front is read by its time, and a job found there is looked up by its key
    assert plans.count("job_due on job") == 2
    assert "Index Cond: (due_at <= now())" not in plans


def test_a_job_that_is_tried_again_has_all_its_attempts_and_no_number_twice(shop):
    # given: its class allows three attempts
    (payment,) = shop.request(5)
    shop.run(settle_later.bind(payment=Payment.ref(payment)))
    shop.fail_until_dead(3)
    (dead,) = dead_jobs(shop.dsn)
    # when
    retry_job(shop.dsn, dead.job, reason="the time has come")
    fresh = shop.query("SELECT failures, failed_at FROM platina_internal.job")
    shop.fail_until_dead(3)
    # then: a worker that still has it from before cannot be taken for a new one
    assert set(fresh) == {(0, None)}
    assert shop.recorder.endings(SETTLE) == ["later", "later", "dead"] * 2
    assert shop.recorder.attempts() == [1, 2, 3, 4, 5, 6]


def test_a_worker_that_still_has_a_skipped_job_cannot_commit_it(shop):
    # given
    shop.bank.answers = [UsageError("a mistake")]
    shop.request(5)
    shop.catch_up()
    (dead,) = dead_jobs(shop.dsn)
    # when
    skip_job(shop.dsn, dead.job, reason="paid in cash")
    # then
    assert shop.query(
        "SELECT count(*) FROM platina_internal.job JOIN platina_internal.run_claim AS c "
        "ON c.id = 'job:' || job.id WHERE seq = %s",
        dead.job,
    ) == [(1,)]


@pytest.mark.parametrize("decide", [retry_job, skip_job])
def test_only_a_dead_job_is_decided_about_and_with_a_reason(shop, decide):
    # given
    shop.request(1)
    # when
    with pytest.raises(UsageError) as unknown:
        decide(shop.dsn, 1, reason="so")
    with pytest.raises(UsageError) as silent:
        decide(shop.dsn, 1, reason=" ")
    # then
    assert "there is no dead job 1" in str(unknown.value)
    assert "without a reason" in str(silent.value)


def test_a_domain_error_sets_the_job_aside_at_once(shop):
    # given
    (payment,) = shop.request(5)
    shop.run(refuse.bind(payment=Payment.ref(payment)))
    # when
    ended = shop.catch_up()
    # then
    assert isinstance(ended, AlreadyEnded)
    assert shop.jobs(APPROVE) == ["dead"]
    assert shop.recorder.endings(APPROVE) == ["dead"]


def test_a_domain_error_that_says_so_is_tried_again_and_then_set_aside(shop):
    # given
    (payment,) = shop.request(5)
    shop.run(settle_later.bind(payment=Payment.ref(payment)))
    # when
    ended = [shop.catch_up_sync()]
    shop.due_now()
    ended.append(shop.catch_up_sync())
    shop.due_now()
    ended.append(shop.catch_up_sync())
    # then
    assert [*map(type, ended)] == [TooEarly] * 3
    assert shop.jobs(SETTLE) == ["dead"]
    assert timedelta(minutes=18) <= shop.recorder.waits()[0] <= timedelta(minutes=20)
    assert timedelta(minutes=36) <= shop.recorder.waits()[1] <= timedelta(minutes=40)


def test_a_use_case_called_by_app_run_raises_whatever_its_class_says(shop):
    # given
    (payment,) = shop.request(5)
    # when
    with pytest.raises(TooEarly) as error:
        shop.run(settle.bind(payment=Payment.ref(payment)))
    # then
    assert error.value.args == (payment,)
    assert shop.jobs(SETTLE) == []


def test_use_cases_without_handlers_need_no_event_loop(shop):
    # given
    ids = shop.request(1, 2, 3)
    shop.run(receipts.bind(ids=ids))
    # when
    ended = shop.catch_up_sync()
    # then
    assert ended is None
    assert shop.receipts() == [" 1 requested", " 2 requested", " 3 requested"]
    assert shop.jobs(RECEIPT) == ["done"] * 3


def test_a_job_for_a_row_that_is_not_there_is_set_aside(shop):
    # given
    shop.run(receipts.bind(ids=[UNKNOWN]))
    # when
    ended = shop.catch_up_sync()
    # then
    assert isinstance(ended, NotFound)
    assert shop.jobs(RECEIPT) == ["dead"]


def test_events_without_an_order_do_not_wait_for_each_other(shop):
    # given
    (payment,) = shop.request(5)
    shop.run(*[see.bind(payment_id=payment)] * 3)
    # when
    shop.catch_up()
    keys = shop.query("SELECT DISTINCT key FROM platina_internal.job WHERE type LIKE '%%Seen'")
    # then
    assert keys == [(None,)]
    assert shop.mailer.sent.count((payment, REQUESTED)) == 3


# --------------------------------------------------------------------------- several workers


def test_many_workers_do_each_job_once(shop):
    # given
    others = shop.other_apps(3)
    # when
    with shop.working(shop.app, *others):
        shop.request(*range(1, 41))
        shop.until(APPROVE, ["done"] * 40)
        shop.until(RECEIPT, ["done"] * 40)
        shop.until(TELL, ["done"] * 40)
    # then
    assert sorted(shop.bank.amounts()) == list(range(1, 41))
    assert shop.versions() == [2] * 40
    assert len(shop.receipts()) == len(shop.mailer.sent) == 40


def test_two_workers_with_one_job_commit_it_once(shop):
    # given: the first worker waits for the bank when its lease ends
    slow, quick = FakeBank(0.3), FakeBank("second")
    shop.request(5)
    # when
    with shop.working(shop.another_app(bank=slow), jobs=1):
        slow.until_called(1)
        shop.due_now()
        shop.catch_up(shop.another_app(bank=quick))
        shop.until(APPROVE, ["done"])
    # then
    assert slow.keys() == quick.keys()
    assert shop.query("SELECT approval, version FROM payments") == [("second", 2)]
    assert shop.jobs(APPROVE) == ["done"]
    assert shop.claims_of_jobs() == 3


def test_two_workers_that_read_the_same_events_make_each_job_once(shop):
    # given: a place in the log that both find
    shop.request(1)
    shop.catch_up()
    shop.request(2, 3)
    # when
    first, second = shop.hand_out_twice()
    # then
    assert (first.moved, first.added) == (True, 2)
    assert (second.moved, second.added) == (False, 0)
    assert shop.jobs(APPROVE) == ["done", "waiting", "waiting"]


def test_a_job_whose_run_committed_is_not_done_again(shop):
    # given: the worker ended between the commit and the note that the job is done
    shop.request(5)
    shop.catch_up()
    shop.forgets_the_ends()
    # when
    ended = shop.catch_up()
    # then
    assert ended is None
    assert shop.bank.amounts() == [5]
    assert len(shop.mailer.sent) == len(shop.receipts()) == 1
    assert shop.jobs(APPROVE) == ["done"]


def test_a_worker_that_is_told_to_end_gives_its_jobs_back(shop):
    # given
    shop.bank.answers = [30.0]
    shop.request(5)
    # when
    with shop.working(shop.app):
        shop.bank.until_called(1)
    due = shop.query("SELECT due_at <= now() FROM platina_internal.job")
    # then
    assert shop.jobs(APPROVE) == ["waiting"]
    assert due == [(True,)]


def test_a_worker_goes_on_after_the_connections_were_cut(shop):
    # given
    shop.request(1)
    # when
    with shop.working(shop.app):
        shop.until(APPROVE, ["done"])
        shop.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        )
        shop.run(see.bind(payment_id=UNKNOWN))
        shop.until(TELL, ["done", "done"])
    # then
    assert (UNKNOWN, REQUESTED) in shop.mailer.sent


def test_a_run_that_loses_its_connection_is_no_failure_of_its_job(shop):
    # given
    shop.request(5)
    # when: the server ends the connection while the use case loads its row
    shop.cut_connection_at("payments")
    failures = shop.query(
        "SELECT failures, failed_at FROM platina_internal.job WHERE error IS NOT NULL"
    )
    shop.due_now()
    shop.catch_up()
    # then
    assert failures == [(0, None)]
    assert shop.recorder.endings(APPROVE) == ["later", "done"]
    assert shop.states() == {5: CONFIRMED}


def test_trouble_with_the_database_leaves_the_count_of_failures_alone(shop):
    # given
    shop.bank.answers = [OSError("away"), unreachable(), OSError("away"), OSError("away")]
    shop.request(5)
    shop.catch_up()
    first = shop.query("SELECT failures, failed_at FROM platina_internal.job")
    # when
    shop.catch_up_when_due(2)
    second = shop.query("SELECT failures, failed_at FROM platina_internal.job")
    shop.catch_up_when_due(1)
    # then
    ((_, began),) = first
    assert (first, second) == ([(1, began)], [(2, began)])
    assert shop.recorder.endings(APPROVE) == ["later", "later", "later", "dead"]
    (dead,) = dead_jobs(shop.dsn)
    assert dead.failures == 3


@pytest.mark.parametrize("ended", [Ended("later", OSError("away")), Ended("dead", OSError("away"))])
def test_a_worker_whose_lease_is_over_changes_nothing(shop, ended):
    # given: another one has the job
    shop.request(5)
    late, _ = shop.taken_twice()
    before = shop.query("SELECT * FROM platina_internal.job")
    # when
    shop.write_down(late, ended)
    # then
    assert shop.query("SELECT * FROM platina_internal.job") == before


def test_a_failure_whose_answer_was_lost_counts_once(shop):
    # given
    shop.request(5)
    _, held = shop.taken_twice()
    # when
    shop.write_down(held, Ended("later", OSError("away")))
    shop.write_down(held, Ended("later", OSError("away")))
    # then
    assert shop.query("SELECT failures FROM platina_internal.job") == [(1,)]


@pytest.mark.parametrize("again", [Ended("later", OSError("no")), Ended("dead", OSError("no"))])
def test_a_job_that_was_set_aside_is_not_changed_by_its_worker(shop, again):
    # given
    shop.request(5)
    _, held = shop.taken_twice()
    shop.write_down(held, Ended("dead", OSError("away")))
    before = shop.query("SELECT * FROM platina_internal.job")
    # when
    shop.write_down(held, again)
    # then
    assert shop.query("SELECT * FROM platina_internal.job") == before


def test_events_from_another_server_stop_a_handler_without_a_place(shop):
    # given
    shop.request(5)
    shop.execute("UPDATE platina_internal.event_log SET xid = '9000000000000'")
    # when
    error = shop.catch_up()
    # then
    assert isinstance(error, ConsumerStopped)
    assert "at transaction 9000000000000, which this server has not begun" in str(error)


def test_a_worker_does_no_more_than_its_number_of_jobs_at_a_time(shop):
    # given
    shop.bank.answers = [0.2, 0.2, 0.2]
    shop.request(1, 2, 3)
    # when
    with shop.working(shop.app, jobs=1):
        shop.bank.until_called(2)
        then = shop.jobs(APPROVE)
        shop.until(APPROVE, ["done"] * 3)
    # then
    assert then == ["done", "waiting", "waiting"]


# --------------------------------------------------------------------------- the tables


def test_done_jobs_expire_with_their_run_ids(shop):
    # given
    shop.bank.answers = ["ok", UsageError("a mistake")]
    shop.request(1, 2)
    shop.catch_up()
    young = expire_jobs(shop.dsn, older_than=timedelta(days=7))
    shop.aged_jobs(8)
    # when
    old = expire_jobs(shop.dsn, older_than=timedelta(days=7))
    # then
    assert (young, old) == (0, 3)
    assert shop.jobs(APPROVE) == ["dead"]
    assert shop.claims_of_jobs() == 0


def test_catching_up_without_handlers_reports_a_take_that_failed(shop):
    # given
    shop.execute("ALTER TABLE platina_internal.job RENAME TO elsewhere")
    # when
    ended = shop.catch_up_sync()
    # then
    (report,) = shop.recorder.troubles
    assert report.error is ended


@pytest.mark.parametrize("threads", [True, False])
def test_what_catching_up_has_no_time_for_is_left_as_it_was(shop, threads):
    # given
    shop.run(receipts.bind(ids=shop.request(1, 2, 3)))
    # when
    ended = shop.out_of_time(threads=threads)
    # then
    assert isinstance(ended, RunTimeout)
    assert "the jobs were not done" in str(ended)
    assert shop.query("SELECT count(*) FROM platina_internal.job WHERE due_at <= now()") == [(3,)]


def test_a_worker_that_cannot_take_the_jobs_of_then_says_so_and_ends(shop, caplog):
    # given
    shop.execute("ALTER TABLE platina_internal.job RENAME TO elsewhere")
    # when
    ended = shop.work_until_stopped()
    # then
    (report,) = shop.recorder.troubles
    assert isinstance(ended, ConsumerStopped)
    assert (report.projection, report.outcome, report.error) == ("then", "stopped", ended)
    assert "platina_internal.job cannot be taken" in caplog.text
    assert "platina internal-schema apply" in str(ended)


def test_a_database_without_the_job_table_says_what_to_do(shop):
    # given
    (payment,) = shop.request(1)
    shop.execute("DROP TABLE platina_internal.job")
    # when
    with pytest.raises(DatabaseError) as stored:
        shop.run(settle_later.bind(payment=Payment.ref(payment)))
    ended = shop.catch_up()
    # then
    assert "platina internal-schema apply" in str(stored.value)
    assert isinstance(ended, PlatinaError)
    assert "platina internal-schema apply" in str(ended)
