"""What a run asks for and how it ends (#17, design 4.6, 10.5; ADR-0002, ADR-0008)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from platina.core.engine.commands import Rollback
from platina.core.engine.result import ConsistencyToken
from platina.core.engine.run import RESOLVE_TRIES
from platina.core.errors import (
    CheckViolation,
    DatabaseError,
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
    load_only,
    pay,
    prepared,
    replay,
    sql_of,
    statements_of,
)

COMMITTED = ConsistencyToken("900", "0/1A")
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


def test_an_event_is_refused_until_events_are_stored():
    # given
    given = prepared(
        "from platina import emit, event\n@event(aggregate=lambda: Paid.order_id)\n"
        "class Paid:\n    order_id: Col[Id[Order]]\n"
        "@usecase\ndef act() -> Changes:\n    return emit(Paid(order_id=key(1)))\n",
        "",
    )
    # when
    trace = replay(given)
    # then
    assert isinstance(trace.error, UsageError)
    assert "does not store events yet" in str(trace.error)
    assert trace.names == ["Pipeline", "Rollback"]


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
    # given: the position is read later, by another transaction
    later = Answers(0, Result("SELECT 1", [("999",)]))
    # when
    trace = replay(pay(), {2: Lost(at=-1), 3: later})
    # then
    assert trace.value().token == COMMITTED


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
    assert trace.error.details == (("Actual load declaration", declared),)
    assert trace.names == ["Pipeline", "Rollback"]
