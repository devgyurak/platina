"""What a run asks for and how it ends (#17, design 4.6, 10.5; ADR-0002, ADR-0008)."""

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from platina.core.engine.commands import Rollback
from platina.core.engine.fingerprint import fingerprint
from platina.core.engine.journal import Attempt
from platina.core.engine.result import ConsistencyToken, RunResult, entity_name
from platina.core.engine.run import RESOLVE_TRIES, RunId
from platina.core.errors import (
    CheckViolation,
    DatabaseError,
    IdempotencyKeyReuse,
    NotFound,
    OutcomeUnknown,
    RelationNotLoaded,
    RetryExhausted,
    RunTimeout,
    UniqueViolation,
    UsageError,
)
from platina.core.plan.options import REPEATABLE_READ, Retry
from tests.support.commits import key
from tests.support.replay import (
    BUDGET,
    BUDGETED,
    CALLER,
    JOB,
    LSN,
    ORDER_ROW,
    RUN,
    SETTINGS,
    START,
    XID,
    Answers,
    Fails,
    Late,
    Lost,
    Result,
    closed_at_every_command,
    eventful,
    eventful_and_more,
    first_words,
    followed,
    followed_by_a_stranger,
    journal_when_closed,
    load_only,
    noting,
    outcome_of,
    pay,
    prepared,
    replay,
    result_of,
    sql_of,
    statements_of,
    tick,
)

COMMITTED = ConsistencyToken("900", "0/1A")
EMPTY = '{"value":null,"created":[]}'
HAPPY = ["Pipeline", "Pipeline", "CommitBatch"]
RETRIED = [*HAPPY, "Rollback", "Sleep", *HAPPY]

# --------------------------------------------------------------------------- without a fault


def test_a_run_loads_its_stages_and_commits_in_one_batch():
    # when
    trace = replay(pay())
    # then
    first, second, last = map(statements_of, trace.commands)
    assert trace.names == HAPPY
    assert sql_of(trace.commands[0])[:2] == [
        "BEGIN ISOLATION LEVEL SERIALIZABLE",
        "INSERT INTO platina_internal.run_claim (id) VALUES (%s)",
    ]
    assert first[1].params == ("run-1",)
    assert (len(first), len(second)) == (3, 1)
    assert sql_of(trace.commands[2])[-3:] == [XID, "COMMIT", LSN]
    assert len(last) == 5
    assert trace.value().token == COMMITTED
    assert (trace.value().run_id, trace.value().already_done) == ("run-1", False)


def test_a_use_case_that_loads_and_changes_nothing_still_claims_its_id():
    # given
    given = prepared("@usecase\ndef act() -> Changes:\n    return Changes()\n", "")
    # when
    trace = replay(given)
    # then
    first, last = trace.commands
    assert (len(sql_of(first)), len(sql_of(last))) == (2, 3)
    assert trace.committed


def test_a_stage_whose_loads_name_no_row_sends_nothing():
    # given
    given = load_only(
        "order: Order, wallet: Annotated[Wallet | None, Load.after(user_wallet)] = INJECTED",
        "order=Order.ref(key(11))",
        [[ORDER_ROW]],
        names="wallet",
    )
    # when
    trace = replay(given)
    # then
    assert trace.names == ["Pipeline", "CommitBatch"]
    assert given.calls == [(None,)]


def test_the_isolation_of_the_use_case_begins_the_transaction():
    # when
    trace = replay(pay(), settings=replace(SETTINGS, isolation=REPEATABLE_READ))
    # then
    assert statements_of(trace.commands[0])[0].sql == "BEGIN ISOLATION LEVEL REPEATABLE READ"


def test_a_budget_heads_every_round_trip_before_the_commit():
    # when
    trace = replay(pay(), settings=BUDGETED)
    # then
    first, second, last = map(statements_of, trace.commands)
    assert "statement_timeout" in first[1].sql
    assert "run_claim" in first[2].sql
    assert "statement_timeout" in second[0].sql
    assert "statement_timeout" in last[0].sql


# --------------------------------------------------------------------------- retries


@pytest.mark.parametrize("sqlstate", ["40001", "40P01"])
@pytest.mark.parametrize("point", [0, 1, 2])
def test_a_conflict_starts_again_from_begin(point, sqlstate):
    # when
    trace = replay(pay(), {point: Fails(sqlstate)}, jitter=0.5)
    # then
    assert trace.names == [*HAPPY[: point + 1], "Rollback", "Sleep", *HAPPY]
    assert trace.sleeps == [0.005]
    assert trace.value().token == COMMITTED


def test_every_attempt_gets_new_ids_and_the_time_of_its_own():
    # given
    given = pay()
    # when
    replay(given, {2: Fails("40001")})
    # then
    assert given.calls == [
        (key(1001), START),
        (key(1002), START + timedelta(minutes=1)),
    ]


def test_the_last_conflict_ends_the_run_when_no_attempt_is_left():
    # when
    trace = replay(
        pay(), {0: Fails("40001"), 3: Fails("40001"), 6: Fails("40P01")}, settings=_tries(3)
    )
    # then
    assert isinstance(trace.error, RetryExhausted)
    assert isinstance(trace.error.__cause__, DatabaseError)
    assert trace.error.__cause__.sqlstate == "40P01"
    assert trace.sleeps == [0.01, 0.02]
    assert isinstance(trace.commands[-1], Rollback)


def test_the_backoff_doubles_up_to_its_cap():
    # when
    trace = replay(
        pay(),
        {0: Fails("40001"), 3: Fails("40001"), 6: Fails("40001")},
        settings=replace(SETTINGS, retry=Retry(base_ms=100, cap_ms=250)),
    )
    # then
    assert trace.sleeps == [0.1, 0.2, 0.25]


@pytest.mark.parametrize(
    ("on_unique", "names"),
    [(True, RETRIED), (False, [*HAPPY, "Rollback"])],
)
def test_a_unique_violation_of_a_write_is_retried_only_on_request(on_unique, names):
    # when
    trace = replay(
        pay(),
        {2: Fails("23505", at=0)},
        settings=replace(SETTINGS, retry=Retry(on_unique=on_unique)),
    )
    # then
    assert trace.names == names
    assert trace.committed == on_unique


FULL = Fails("53200", source_file="predicate.c")


@pytest.mark.parametrize("point", [0, 1, 2])
def test_a_server_that_cannot_track_the_transaction_is_asked_again(point):
    # when
    trace = replay(pay(), {point: FULL}, jitter=0.5)
    # then
    assert trace.names == [*HAPPY[: point + 1], "Rollback", "Sleep", *HAPPY]
    assert trace.value().token == COMMITTED


@pytest.mark.parametrize("source_file", ["lock.c", "mcxt.c", None])
def test_another_lack_of_memory_ends_the_run(source_file):
    # when
    trace = replay(pay(), {1: Fails("53200", source_file=source_file)})
    # then
    assert trace.names == [*HAPPY[:2], "Rollback"]
    assert isinstance(trace.error, DatabaseError)
    assert trace.error.sqlstate == "53200"


def test_a_lack_of_memory_after_the_commit_does_not_run_it_again():
    # when
    trace = replay(pay(), {2: Fails("53200", at=-1, source_file="predicate.c")})
    # then
    assert trace.names == [*HAPPY, "FreshLsn"]
    assert trace.committed


@pytest.mark.parametrize("last", [FULL, Fails("40001")])
def test_the_error_names_the_open_transaction_as_the_cause(last):
    # when: one attempt that met it is enough
    trace = replay(pay(), {0: FULL, 3: last}, settings=_tries(2))
    # then
    assert isinstance(trace.error, RetryExhausted)
    assert "no room left to track SERIALIZABLE transactions" in str(trace.error)
    assert "pg_stat_activity" in str(trace.error)


def _tries(count):
    return replace(SETTINGS, retry=Retry(max_attempts=count))


# --------------------------------------------------------------------------- errors that end a run


@pytest.mark.parametrize("sqlstate", ["23514", "57014", "42P01", "55P03"])
@pytest.mark.parametrize("point", [0, 1, 2])
def test_any_other_error_is_raised_as_it_is_after_a_rollback(point, sqlstate):
    # when
    trace = replay(pay(), {point: Fails(sqlstate)})
    # then
    assert isinstance(trace.error, DatabaseError)
    assert trace.error.sqlstate == sqlstate
    assert trace.names == [*HAPPY[: point + 1], "Rollback"]


@pytest.mark.parametrize(
    ("sqlstate", "hint"),
    [
        ("42P01", "`platina internal-schema apply` creates"),
        ("42703", "`platina internal-schema apply` creates"),
        ("42501", "--grant-to <this role>"),
    ],
)
def test_platina_s_own_tables_are_named_when_the_claim_cannot_use_them(sqlstate, hint):
    # when
    trace = replay(pay(), {0: Fails(sqlstate, at=1)})
    # then
    error = trace.error
    assert isinstance(error, DatabaseError)
    assert (error.sqlstate, error.usecase) == (sqlstate, "shop.usecases.run_act")
    assert "Platina's own tables" in str(error)
    assert hint in str(error.hint)
    assert isinstance(error.__cause__, DatabaseError)
    assert str(error.__cause__.args[0]) in str(error)


@pytest.mark.parametrize("point", [0, 1])
def test_a_connection_lost_before_the_commit_batch_wrote_nothing(point):
    # when
    trace = replay(pay(), {point: Lost()})
    # then
    assert isinstance(trace.error, DatabaseError)
    assert trace.names == HAPPY[: point + 1]


def test_an_exception_of_the_use_case_rolls_back_and_leaves_unchanged():
    # given
    given = prepared(
        "class Refused(Exception): pass\nREFUSED = Refused()\n"
        "@usecase\ndef act() -> Changes:\n    raise REFUSED\n",
        "",
    )
    # when
    trace = replay(given)
    # then
    assert trace.error is given.module.REFUSED
    assert trace.names == ["Pipeline", "Rollback"]


def test_a_stop_iteration_of_the_use_case_is_an_error_and_not_a_result():
    # given
    given = prepared("@usecase\ndef act() -> Changes:\n    return next(iter([]))\n", "")
    # when
    trace = replay(given)
    # then
    assert isinstance(trace.error, RuntimeError)
    assert isinstance(trace.error.__cause__, StopIteration)
    assert trace.names == ["Pipeline", "Rollback"]


def test_an_event_is_the_last_write_of_the_commit_batch():
    # when
    trace = replay(noting())
    # then
    assert trace.names == ["Pipeline", "CommitBatch"]
    assert "event_log" in trace.last_batch[0]


@pytest.mark.parametrize(
    ("sqlstate", "error", "message"),
    [
        ("23502", NotFound, "an aggregate that has no row"),
        ("42P01", DatabaseError, "tables are missing from this database, or older"),
        ("42501", DatabaseError, "this role may not use"),
    ],
)
def test_a_refused_event_says_what_is_missing(sqlstate, error, message):
    # when
    trace = replay(noting(), {1: Fails(sqlstate, message="no platina_internal.event_log")})
    # then
    assert type(trace.error) is error
    assert message in str(trace.error)


@pytest.mark.parametrize("sqlstate", ["42P01", "42703", "42501"])
def test_a_root_s_table_that_the_event_cannot_write_is_not_one_of_platina_s(sqlstate):
    # when
    trace = replay(noting(), {1: Fails(sqlstate, message='no relation "orders"')})
    # then
    assert str(trace.error).startswith('no relation "orders"')


def test_a_table_with_a_name_like_the_log_is_the_user_s():
    # when
    trace = replay(noting(), {1: Fails("42P01", message='relation "event_logs" does not exist')})
    # then
    assert str(trace.error).startswith('relation "event_logs"')


def test_a_projection_never_sees_an_event_that_cannot_be_stored():
    # when
    trace = replay(eventful(order="None"))
    # then
    assert isinstance(trace.error, UsageError)
    assert trace.error.field == "order_id"


def test_a_missing_aggregate_is_found_behind_every_other_statement():
    # given: a budget, a key of the caller, a key the database makes, projections, an ordered event
    given = eventful_and_more()
    # when
    whole = replay(given, settings=BUDGETED, run_id=CALLER)
    trace = replay(given, {1: Fails("23502", 5)}, settings=BUDGETED, run_id=CALLER)
    conflict = replay(given, {1: Fails("40001", 3)}, settings=BUDGETED, run_id=CALLER)
    # then
    assert [*map(first_words, whole.last_batch)][3:6] == [
        'INSERT INTO "alls"',
        'INSERT INTO "counts"',
        "WITH b0",
    ]
    assert type(trace.error) is NotFound
    assert conflict.journal[0].refused == BOTH[:1]


def test_a_row_without_a_required_value_is_no_missing_aggregate():
    # when
    trace = replay(eventful(), {1: Fails("23502")})
    # then
    assert type(trace.error) is DatabaseError


def test_an_event_that_cannot_be_stored_names_its_field_and_the_use_case():
    # when
    trace = replay(noting("None"))
    # then
    assert isinstance(trace.error, UsageError)
    assert (trace.error.field, trace.error.usecase) == ("note", "shop.usecases.run_act")
    assert trace.names == ["Pipeline", "Rollback"]


def test_an_event_of_a_class_outside_the_app_is_refused():
    # given
    given = noting()
    # when
    trace = replay(replace(given, entities=replace(given.entities, events=())))
    # then
    assert "Noted is not an event of this app" in str(trace.error)


def test_a_row_of_an_entity_outside_the_app_is_refused():
    # given: imported, not defined, by the app's module
    given = prepared(
        "from platina import insert\nfrom tests.support.commits import Node\n"
        "@usecase\ndef act() -> Changes:\n    return insert(Node())\n",
        "",
    )
    # when
    trace = replay(given)
    # then
    assert isinstance(trace.error, UsageError)
    assert "Node is not an entity of this app" in str(trace.error)
    assert "tests.support.commits" in str(trace.error)
    assert trace.names == ["Pipeline", "Rollback"]


def test_rows_that_cannot_be_read_end_the_run():
    # given
    unreadable = CheckViolation("not a date")
    # when
    trace = replay(pay(), {0: Answers(2, Result("SELECT 1", unreadable))})
    # then
    assert trace.error is unreadable
    assert trace.names == ["Pipeline", "Rollback"]


def test_a_run_closed_at_any_command_asks_for_nothing_more():
    # when
    ended = closed_at_every_command(pay())
    # then
    assert ended == ["closed"] * 3


# --------------------------------------------------------------------------- the budget


@pytest.mark.parametrize(("point", "stage"), [(0, "load"), (1, "load"), (2, "commit")])
@pytest.mark.parametrize(
    ("fault", "sqlstate"), [(Late(), None), (Fails("57014", deadline_passed=True), "57014")]
)
def test_a_deadline_ends_the_run_and_says_where(point, stage, fault, sqlstate):
    # when
    trace = replay(pay(), {point: fault}, settings=BUDGETED)
    # then
    error = trace.error
    assert isinstance(error, RunTimeout)
    assert (error.stage, error.sqlstate, error.budget) == (stage, sqlstate, BUDGET)
    assert not trace.open
    assert not trace.committed


def test_a_deadline_without_a_connection_says_why_there_was_none():
    # given
    refused = DatabaseError("cannot connect: no such host", sqlstate=None)
    # when
    trace = replay(pay(), {0: Late(refused)}, settings=BUDGETED)
    # then
    assert isinstance(trace.error, RunTimeout)
    assert trace.error.__cause__ is refused
    assert trace.error.sqlstate is None
    assert "Database: cannot connect: no such host" in str(trace.error)
    assert "raise `timeout=`" not in str(trace.error)


def test_a_deadline_after_a_retry_says_where_the_new_attempt_was():
    # when: the first attempt came as far as its commit
    trace = replay(pay(), {2: Fails("40001"), 5: Late()}, settings=BUDGETED)
    # then
    assert isinstance(trace.error, RunTimeout)
    assert trace.error.stage == "load"


def test_a_backoff_past_the_deadline_is_not_begun():
    # when
    trace = replay(pay(), {2: Fails("40001"), 4: Late()}, settings=BUDGETED)
    # then
    error = trace.error
    assert isinstance(error, RunTimeout)
    assert error.stage == "backoff"
    assert isinstance(error.__cause__, DatabaseError)
    assert error.__cause__.sqlstate == "40001"
    assert "2s ran out (backoff)" in str(error)


@pytest.mark.parametrize(("settings", "deadline_passed"), [(SETTINGS, True), (BUDGETED, False)])
def test_a_cancel_that_is_not_the_budgets_stays_a_database_error(settings, deadline_passed):
    # when
    trace = replay(pay(), {1: Fails("57014", deadline_passed=deadline_passed)}, settings=settings)
    # then
    assert isinstance(trace.error, DatabaseError)


# --------------------------------------------------------------------------- the commit


def test_a_commit_answered_with_rollback_is_an_error():
    # when
    trace = replay(pay(), {2: Answers(3, Result("ROLLBACK"))})
    # then
    assert isinstance(trace.error, DatabaseError)
    assert "answered with ROLLBACK" in str(trace.error)


@pytest.mark.parametrize("fault", [Fails("57014", at=-1, deadline_passed=True), Lost(at=-1)])
def test_a_fault_after_the_commit_does_not_undo_it(fault):
    # when
    trace = replay(pay(), {2: fault}, settings=BUDGETED)
    # then
    assert trace.names == [*HAPPY, "FreshLsn"]
    assert trace.value().token == COMMITTED


def test_the_transaction_of_the_commit_is_told_even_when_its_position_was_lost():
    # when: the position is read later, by another transaction, which gets no ID of its own
    trace = replay(pay(), {2: Lost(at=-1)})
    # then
    assert trace.value().token == COMMITTED
    assert len(sql_of(trace.commands[-1])) == 1


def test_a_position_that_cannot_be_read_is_unknown_and_no_error():
    # when
    trace = replay(pay(), {2: Fails("57014", at=-1), 3: Lost()})
    # then
    assert trace.value().token == ConsistencyToken("900", None)


@pytest.mark.parametrize(
    ("at", "token"), [(2, ConsistencyToken(None, "0/1A")), (4, ConsistencyToken("900", None))]
)
def test_a_position_that_is_no_text_is_unknown_and_no_error(at, token):
    # given
    unreadable = Result("SELECT 1", DatabaseError("unreadable", sqlstate=None))
    # when
    trace = replay(pay(), {2: Answers(at, unreadable)})
    # then
    assert trace.value().token == token


# --------------------------------------------------------------------------- an unknown outcome


def test_a_lost_commit_that_took_effect_is_found_by_claiming_the_id_again():
    # when
    trace = replay(pay(), {2: Lost(at=3, committed=True)})
    # then
    assert trace.names == [*HAPPY, "ResolveClaim", "Rollback", "FreshLsn"]
    assert trace.value().token == COMMITTED
    assert not trace.value().already_done
    assert trace.claimed == {RUN.key}


def test_a_lost_commit_that_did_not_take_effect_is_run_again():
    # when
    trace = replay(pay(), {2: Lost(at=3)})
    # then
    assert trace.names == [*HAPPY, "ResolveClaim", "Rollback", *HAPPY]
    assert trace.claimed == {RUN.key}
    assert trace.committed


def test_an_unknown_outcome_is_known_before_the_run_gives_up():
    # when
    trace = replay(pay(), {2: Lost()}, settings=_tries(1))
    # then
    assert isinstance(trace.error, RetryExhausted)
    assert trace.names == [*HAPPY, "ResolveClaim", "Rollback"]


def test_a_deadline_after_an_unknown_outcome_is_a_timeout_of_the_next_attempt():
    # when
    trace = replay(pay(), {2: Lost(), 5: Late()}, settings=BUDGETED)
    # then
    assert isinstance(trace.error, RunTimeout)
    assert trace.names == [*HAPPY, "ResolveClaim", "Rollback", "Pipeline"]


def test_a_conflict_after_an_unknown_outcome_is_retried():
    # when
    trace = replay(pay(), {2: Lost(), 5: Fails("40001")})
    # then
    assert trace.sleeps == [0.02]
    assert trace.committed


@pytest.mark.parametrize("fault", [Lost(), Fails("57P03", at=0), Fails("40001")])
def test_asking_for_the_outcome_is_repeated_when_it_fails(fault):
    # when
    trace = replay(pay(), {2: Lost(committed=True), 3: fault}, settings=BUDGETED)
    # then
    assert trace.names.count("ResolveClaim") == 2
    assert trace.names.count("Rollback") == 2 - isinstance(fault, Lost)
    assert trace.unbounded == trace.names[3:]
    assert trace.value().token == COMMITTED


def test_an_outcome_nobody_can_tell_ends_with_the_run_id():
    # given
    unreachable = dict.fromkeys(range(3, 100), Fails("57P03"))
    # when
    trace = replay(pay(), {2: Lost(committed=True), **unreachable})
    # then
    error = trace.error
    assert isinstance(error, OutcomeUnknown)
    assert (error.run_id, error.usecase) == ("run-1", "shop.usecases.run_act")
    assert isinstance(error.__cause__, DatabaseError)
    assert error.__cause__.sqlstate == "57P03"
    assert trace.names.count("ResolveClaim") == RESOLVE_TRIES
    assert trace.sleeps == [0.1, 0.2, 0.4, 0.8, 1.6, 3.2, 5.0]


# --------------------------------------------------------------------------- a claimed ID


@pytest.mark.parametrize(
    "settings", [SETTINGS, BUDGETED, replace(BUDGETED, retry=Retry(on_unique=True))]
)
def test_a_job_another_worker_completed_is_done(settings):
    # when
    trace = replay(pay(), run_id=JOB, claimed=True, settings=settings)
    # then
    assert trace.names == ["Pipeline", "Rollback", "FreshLsn"]
    assert trace.value().already_done
    assert trace.value().run_id == "job-1"


def test_a_job_whose_own_commit_was_lost_is_done_too():
    # when
    trace = replay(pay(), {2: Lost(committed=True)}, run_id=JOB)
    # then
    assert trace.value().already_done


def test_an_automatic_id_that_is_taken_is_an_error():
    # when
    trace = replay(pay(), claimed=True)
    # then
    assert isinstance(trace.error, UniqueViolation)
    assert trace.names == ["Pipeline", "Rollback"]


# --------------------------------------------------------------------------- a caller's key


def test_a_run_with_a_key_stores_its_result_in_the_commit_batch():
    # when
    trace = replay(pay(), run_id=CALLER)
    # then
    storing = statements_of(trace.commands[2])[-4]
    assert storing.sql.startswith("INSERT INTO platina_internal.run_result ")
    assert storing.params[0] == "key:request-1"
    assert trace.names == HAPPY
    assert trace.value().run_id == "request-1"


@pytest.mark.parametrize("run_id", [RUN, JOB])
def test_no_other_run_stores_a_result(run_id):
    # when
    trace = replay(pay(), run_id=run_id)
    # then
    assert "run_result" not in str(trace.commands)


def test_a_key_that_ran_before_gives_the_stored_result_without_the_use_case():
    # given
    given = pay()
    stored = fingerprint(given.record.name, given.arguments)
    # when
    trace = replay(given, run_id=CALLER, claimed=True, stored=[(stored, "777", EMPTY)])
    # then
    assert trace.names == ["Pipeline", "Rollback", "StoredResult", "FreshLsn"]
    assert trace.value().already_done
    assert trace.value().token == ConsistencyToken("777", "0/1A")
    assert given.calls == []


def test_the_stored_result_is_read_in_a_transaction_of_its_own():
    # when
    trace = replay(pay(), {2: Lost(committed=True)}, run_id=CALLER)
    # then
    begin, select, commit = sql_of(trace.commands[5])
    assert begin == "BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY"
    assert "run_result" in select
    assert commit == "COMMIT"
    assert trace.unbounded == ["ResolveClaim", "Rollback", "StoredResult", "FreshLsn"]


def test_a_key_of_a_run_with_other_arguments_is_refused():
    # when
    trace = replay(pay(), run_id=CALLER, claimed=True, stored=[(b"other", "777", EMPTY)])
    # then
    assert isinstance(trace.error, IdempotencyKeyReuse)
    assert "use a new key for a new request" in str(trace.error)
    assert trace.names == ["Pipeline", "Rollback", "StoredResult"]


def test_a_key_that_expires_between_the_claim_and_the_read_is_claimed_again():
    # when: the claim is still there for the script, so every attempt meets it
    trace = replay(pay(), run_id=CALLER, claimed=True, settings=_tries(3))
    # then
    assert isinstance(trace.error, RetryExhausted)
    assert trace.names == ["Pipeline", "Rollback", "StoredResult"] * 3


def test_a_result_that_cannot_be_read_says_that_the_run_committed():
    # given
    lost = dict.fromkeys(range(2, 40), Lost())
    # when
    trace = replay(pay(), lost, run_id=CALLER, claimed=True)
    # then
    assert "committed, and its stored result could not be read" in str(trace.error)
    assert "call again with the same key" in str(trace.error)
    assert trace.names.count("StoredResult") == RESOLVE_TRIES


def test_a_database_that_does_not_answer_is_asked_again_for_the_result():
    # given
    starting = dict.fromkeys(range(2, 100), Fails("57P03", at=1))
    # when
    trace = replay(pay(), starting, run_id=CALLER, claimed=True, settings=BUDGETED)
    # then
    assert isinstance(trace.error, DatabaseError)
    assert trace.error.sqlstate == "57P03"
    assert trace.sleeps == [0.1, 0.2, 0.4, 0.8, 1.6, 3.2, 5.0]
    assert trace.unbounded == trace.names[1:]


@pytest.mark.parametrize("sqlstate", ["42P01", "42703", "42501"])
@pytest.mark.parametrize(
    ("fault_at", "claimed", "statement"), [(2, False, -4), (2, True, 1)], ids=["stored", "read"]
)
def test_the_result_s_table_is_named_when_it_cannot_be_used(fault_at, claimed, statement, sqlstate):
    # when
    trace = replay(pay(), {fault_at: Fails(sqlstate, at=statement)}, run_id=CALLER, claimed=claimed)
    # then
    assert isinstance(trace.error, DatabaseError)
    assert trace.error.sqlstate == sqlstate
    assert "Platina's own tables" in str(trace.error)
    assert isinstance(trace.error.__cause__, DatabaseError)
    assert trace.sleeps == []
    assert trace.names[-1] == "Rollback"


@pytest.mark.parametrize(("run_id", "write"), [(RUN, 0), (RUN, 1), (CALLER, 0), (CALLER, 1)])
def test_a_table_of_the_app_is_not_taken_for_one_of_platina_s(run_id, write):
    # when: a write of the commit batch
    trace = replay(pay(), {2: Fails("42P01", at=write)}, run_id=run_id)
    # then
    assert isinstance(trace.error, DatabaseError)
    assert "Platina's own tables" not in str(trace.error)


def test_a_table_of_the_app_is_not_taken_for_one_of_platina_s_in_a_second_attempt():
    # given: the commit batch of the first attempt had the result's row at a place of its own
    faults = {2: Fails("40001"), 5: Fails("42P01", at=2)}
    # when
    trace = replay(pay(), faults, run_id=CALLER)
    # then
    assert isinstance(trace.error, DatabaseError)
    assert trace.error.sqlstate == "42P01"
    assert "Platina's own tables" not in str(trace.error)


def test_an_unknown_outcome_of_a_key_names_the_key_as_the_caller_wrote_it():
    # given
    unreachable = dict.fromkeys(range(3, 100), Fails("57P03"))
    # when
    trace = replay(pay(), {2: Lost(committed=True), **unreachable}, run_id=CALLER)
    # then
    assert isinstance(trace.error, OutcomeUnknown)
    assert trace.error.run_id == "request-1"


@pytest.mark.parametrize(
    ("run_id", "stored"),
    [(RunId("1"), "1"), (RunId("1", "job"), "job:1"), (RunId("1", "caller"), "key:1")],
)
def test_the_ids_of_different_kinds_cannot_meet(run_id, stored):
    # when / then
    assert run_id.stored == stored


def test_an_argument_without_a_canonical_form_is_refused_before_anything_runs():
    # given
    given = replace(pay(), arguments={"order": object()})
    # when / then
    with pytest.raises(UsageError, match="the argument order holds a object"):
        replay(given, run_id=CALLER)


# --------------------------------------------------------------------------- what a run gives back


def test_a_run_gives_the_returned_value_and_the_keys_the_database_made():
    # given
    given = tick()
    # when
    result = replay(given).value()
    # then
    assert result.value == {"order": key(11), "ticks": 2}
    assert result.created(given.module.Tick) == (501, 502)


def test_a_repeated_request_gets_the_same_value_and_keys():
    # given
    given = tick()
    first = replay(given, run_id=CALLER)
    kept = result_of(first)
    # when
    again = replay(given, run_id=CALLER, claimed=True, stored=[kept])
    # then
    assert first.names == ["Pipeline", "CommitBatch"]
    assert again.value().value == first.value().value == {"order": key(11), "ticks": 2}
    assert again.value().created(given.module.Tick) == (501, 502)


def test_the_keys_that_were_lost_with_the_connection_are_an_error_when_asked_for():
    # given
    given = tick()
    # when
    before = replay(given, {1: Lost(at=1, committed=True)}).value()
    after = replay(given, {1: Lost(at=3, committed=True)}).value()
    # then
    assert after.created(given.module.Tick) == (501, 502)
    assert before.value == {"order": key(11), "ticks": 2}
    with pytest.raises(DatabaseError, match="the run committed, and the keys"):
        before.created(given.module.Tick)


@pytest.mark.parametrize("run_id", [RUN, CALLER])
def test_the_keys_are_found_behind_the_statement_of_the_budget(run_id):
    # given
    given = tick()
    # when
    result = replay(given, settings=BUDGETED, run_id=run_id).value()
    # then
    assert result.created(given.module.Tick) == (501, 502)


def test_the_keys_of_several_inserts_of_an_entity_are_one_answer():
    # given
    tick_class = tick().module.Tick
    made = (
        (entity_name(tick_class), (1, 2)),
        ("shop.Other", (9,)),
        (entity_name(tick_class), (3,)),
    )
    # when
    result = RunResult("1", COMMITTED, created_keys=made)
    # then
    assert result.created(tick_class) == (1, 2, 3)
    assert hash(result) == hash(RunResult("1", COMMITTED, created_keys=made))


@pytest.mark.parametrize("asked", ["Order", "'Tick'", "None", "5"])
def test_only_an_entity_whose_key_the_database_makes_has_created_keys(asked):
    # given
    given = tick()
    cls: Any = eval(asked, vars(given.module))
    # when / then
    with pytest.raises(UsageError, match=r"Changes\.returning\(order\.id\)"):
        replay(given).value().created(cls)


def test_a_value_that_cannot_be_stored_is_refused_only_with_a_key():
    # given
    given = prepared(
        "@usecase\ndef act() -> Changes:\n    return Changes().returning(object())\n", ""
    )
    # when
    plain, keyed = replay(given), replay(given, run_id=CALLER)
    # then
    assert type(plain.value().value) is object
    assert isinstance(keyed.error, UsageError)
    assert "returned a object, which cannot be stored" in str(keyed.error)
    assert not keyed.committed
    assert "CommitBatch" not in keyed.names


# --------------------------------------------------------------------------- a relation not loaded


def test_the_cause_of_a_relation_that_was_not_loaded_is_kept():
    # given
    given = prepared(
        "from platina import RelationNotLoaded\n@usecase\ndef act() -> Changes:\n"
        "    raise RelationNotLoaded('no') from LookupError('why')\n",
        "",
    )
    # when
    trace = replay(given)
    # then
    assert isinstance(trace.error, RelationNotLoaded)
    assert isinstance(trace.error.__cause__, LookupError)


@pytest.mark.parametrize(
    ("parameters", "rows", "read", "declared"),
    [
        ("order: Order", [], "order.items", "order: Order"),
        (
            "order: Annotated[Order, Load(Order.items.where(Item.count > 1).load("
            "Item.allocations), Order.user)]",
            [[], [], [(key(1),)]],
            "order.user.roles",
            "order: Load(Order.items.where(...).load(Item.allocations), Order.user)",
        ),
        (
            "order: Annotated[Order, Load(Order.items.count())]",
            [[]],
            "order.items[0]",
            "order: Load(Order.items.count())",
        ),
        (
            "order: Order, wallet: Annotated[Wallet | None, Load.when(Order.count > 5, "
            "match=Wallet.user_id == Order.user_id)] = INJECTED",
            [[]],
            "order.items",
            "order: Order",
        ),
        (
            "order: Order, items: Annotated[Sequence[Item], Load.after(all_items)] = INJECTED",
            [],
            "items",
            "order: Order",
        ),
    ],
    ids=["nothing", "another", "a part", "beside another entity", "in a load function"],
)
def test_a_relation_that_was_not_loaded_shows_what_was_declared(parameters, rows, read, declared):
    # given
    given = load_only(
        parameters,
        "order=Order.ref(key(11))",
        [[ORDER_ROW], *rows],
        before="def all_items(order: Order) -> list[Item]:\n"
        "    return [Item.ref(item.id) for item in order.items]\n",
        names=read,
    )
    # when
    trace = replay(given)
    # then
    assert isinstance(trace.error, RelationNotLoaded)
    assert trace.error.usecase == "shop.usecases.run_act"
    assert trace.error.details[-1] == ("Actual load declaration", declared)
    assert trace.names == ["Pipeline", "Rollback"]


# --------------------------------------------------------------------------- projections


def test_projections_are_written_between_the_rows_and_the_event():
    # when
    trace = replay(eventful())
    # then
    assert [*map(first_words, trace.last_batch)] == [
        'UPDATE "orders"',
        'INSERT INTO "alls"',
        'INSERT INTO "counts"',
        "INSERT INTO platina_internal.event_log",
        "SELECT pg_current_xact_id()::text",
        "COMMIT",
        "SELECT pg_current_wal_insert_lsn()::text",
    ]


NOTED = (
    '{"order":["ref","shop.usecases.Order","id",["UUID","' + str(key(11)) + '"],null],'
    '"count":["int","%d"],"day":null}'
)


def test_the_use_cases_of_then_are_stored_in_the_commit_batch():
    # when
    trace = replay(followed())
    # then
    assert [*map(first_words, trace.last_batch)] == [
        'UPDATE "orders"',
        "INSERT INTO platina_internal.job",
        "SELECT pg_current_xact_id()::text",
        "COMMIT",
        "SELECT pg_current_wal_insert_lsn()::text",
    ]
    assert statements_of(trace.commands[-1])[1].params == (
        ["shop.usecases.note"] * 2,
        [NOTED % 0, NOTED % 1],
    )


def test_a_use_case_that_the_app_does_not_have_follows_nothing():
    # when
    trace = replay(followed_by_a_stranger())
    # then
    assert isinstance(trace.error, UsageError)
    assert "names shop.usecases.note, which is not a use case of this app" in str(trace.error)
    assert not trace.committed


def test_a_database_without_the_job_table_names_the_command():
    # when
    trace = replay(followed(), {1: Fails("42P01", at=1)})
    # then
    assert "platina internal-schema apply" in str(trace.error)


BOTH = ("shop.usecases.alls", "shop.usecases.counts")


@pytest.mark.parametrize(
    ("at", "refused"),
    [(0, ()), (1, BOTH[:1]), (2, BOTH[1:]), (3, ()), (5, ())],
    ids=["the row", "the first projection", "the second", "the event", "the commit"],
)
def test_an_attempt_says_which_projection_met_the_conflict(at, refused):
    # when
    trace = replay(eventful(), {1: Fails("40001", at)})
    # then
    assert trace.journal == [
        Attempt("conflict", "40001", BOTH, refused),
        Attempt("committed", None, BOTH),
    ]


@pytest.mark.parametrize(
    ("faults", "outcomes"),
    [
        ({0: Fails("40001"), 3: Fails("23514")}, ["conflict", "failed"]),
        ({2: Lost(at=4, committed=True)}, ["committed"]),
        ({2: Lost(at=4)}, ["unknown", "committed"]),
        ({1: Late()}, ["deadline"]),
    ],
)
def test_the_journal_has_every_attempt(faults, outcomes):
    # when
    trace = replay(pay(), faults, settings=BUDGETED)
    # then
    assert [*map(outcome_of, trace.journal)] == outcomes


def test_a_lost_answer_to_the_commit_of_a_key_ends_as_claimed():
    # when
    trace = replay(eventful(), {1: Lost(at=-2, committed=True)}, run_id=CALLER)
    # then
    assert [*map(outcome_of, trace.journal)] == ["claimed"]


@pytest.mark.parametrize("number", [0, 1])
def test_a_run_that_is_cancelled_notes_its_attempt(number):
    # when
    journal = journal_when_closed(eventful(), number)
    # then
    assert [*map(outcome_of, journal)] == ["cancelled"]


def test_a_run_that_is_cancelled_between_attempts_notes_nothing_more():
    # when: the rollback and the wait are commands 1 and 2
    journal = journal_when_closed(eventful(), 2, {0: Fails("40001")})
    # then
    assert [*map(outcome_of, journal)] == ["conflict"]


def test_a_repeated_request_ends_its_attempt_as_claimed():
    # given
    before = replay(eventful(), run_id=CALLER)
    # when
    trace = replay(eventful(), run_id=CALLER, claimed=True, stored=[result_of(before)])
    # then
    assert trace.journal == [Attempt("claimed", "23505")]
