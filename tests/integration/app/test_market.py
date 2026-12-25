"""Use cases 6, 8 and 9 of spike 0002 through ``App`` on PostgreSQL: the exit of Phase 1a
(design 9.6)."""

import gc
from decimal import Decimal
from functools import partial
from uuid import UUID

import anyio
import pytest

from platina import (
    CheckViolation,
    DatabaseError,
    ForeignKeyViolation,
    NotFound,
    Pool,
    RunTimeout,
    UsageError,
    VersionMismatch,
)
from platina.drivers.psycopg import async_
from tests.market.models import Account, Address, Item, Leg, Money, Order, Transfer, User
from tests.market.usecases import (
    AddressInput,
    CannotMerge,
    InsufficientFunds,
    InvalidAddress,
    InvalidTransfer,
    ProfilePatch,
    edit_profile,
    merge,
    transfer,
)
from tests.support.cancellation import (
    WAIT_FOR_THE_LOCK,
    end_the_loop_while_configuring,
    end_the_loop_while_connecting,
)
from tests.support.commits import key
from tests.support.market import (
    Market,
    aclose_beside_a_ticking_loop,
    connections_after_a_cancelled_block,
    connections_after_a_refused_close,
    connections_around_a_fork,
    ended_within,
    errors,
    leave,
    messages_of,
    most_connections,
    round_trips,
    run_ids,
    run_in_a_loop,
    run_in_a_loop_closed_early,
    run_in_two_loops,
    run_once,
    silent_app,
    stored_address,
)

tasks_left_behind = pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
"""asyncio reports the tasks of a loop that was closed over them when they are collected."""

both = pytest.mark.parametrize("variant", ["run", "run_sync"])


@pytest.fixture
def market(database_dsn):
    with Market(database_dsn) as market:
        yield market


def merging(src=22, dst=21, user_id=None):
    return merge.bind(src=Order.ref(key(src)), dst=Order.ref(key(dst)), user_id=user_id)


def moving(amount, src=41, dst=42):
    return transfer.bind(
        src=Account.ref(key(src)),
        dst=Account.ref(key(dst)),
        amount=Money(amount=Decimal(amount)),
    )


def editing(patch, version=1):
    return edit_profile.bind(user=User.ref(key(1), expected_version=version), patch=patch)


# --------------------------------------------------------------------------- 6. order merge


@both
def test_a_merge_adds_quantities_copies_the_rest_and_deletes_the_source(market, variant):
    # when: R6.2 to R6.5
    market.run(variant, merging(user_id=key(1)))
    # then
    assert market.columns(Item, "order_id", "variant", "quantity", "position") == [
        (key(21), "jam", 2, 1),
        (key(21), "rye", 1, 2),
        (key(21), "tea", 4, 0),
    ]
    assert market.columns(Order, "id", "user_id", "total_amount", "version") == [
        (key(21), key(1), Decimal(57), 2)
    ]


@pytest.mark.parametrize(
    ("src", "error"),
    [
        pytest.param(21, CannotMerge, id="into itself, R6.1"),
        pytest.param(22, ForeignKeyViolation, id="for a user that is none"),
    ],
)
def test_a_merge_that_is_refused_changes_nothing(market, src, error):
    # given
    before = market.columns(Item, "id", "order_id", "quantity")
    # when
    with pytest.raises(error):
        market.run("run", merging(src=src, user_id=key(99)))
    # then
    assert market.columns(Item, "id", "order_id", "quantity") == before
    assert market.claims() == 0


def test_two_merges_of_one_order_apply_once(market):
    # when: R6.6
    ended = market.together([merging(), merging()])
    # then: the second finds the source gone
    assert errors(ended) == [NotFound]
    assert market.columns(Item, "variant", "quantity") == [("jam", 2), ("rye", 1), ("tea", 4)]


# --------------------------------------------------------------------------- 8. transfer


@both
def test_a_transfer_moves_the_amount_and_records_two_legs(market, variant):
    # when: R8.2 and R8.3
    market.run(variant, moving(30))
    # then
    ((transfer_id, amount),) = market.columns(Transfer, "id", "amount_amount")
    assert amount == 30
    assert market.columns(Leg, "account_id", "side", "amount_amount", "transfer_id") == [
        (key(41), "credit", 30, transfer_id),
        (key(42), "debit", 30, transfer_id),
    ]
    assert market.balances() == [70, 30, 0]


@pytest.mark.parametrize(
    ("bound", "error"),
    [
        (moving(0), InvalidTransfer),
        (moving(1, dst=41), InvalidTransfer),
        (moving(101), InsufficientFunds),
        (moving(1, dst=99), NotFound),
    ],
)
def test_a_refused_transfer_leaves_as_its_own_error_and_writes_nothing(market, bound, error):
    # when / then: R8.1 and R8.4
    with pytest.raises(error):
        market.run("run", bound)
    assert market.balances() == [100, 0, 0]
    assert market.claims() == 0


def test_concurrent_transfers_never_overdraw_an_account(market):
    # when: 15 times 10 out of 100, at once (R8.6)
    ended = market.together([moving(10)] * 15)
    # then
    assert errors(ended) == [InsufficientFunds] * 5
    assert market.balances() == [0, 100, 0]
    assert market.claims() == 10


def test_transfers_from_several_threads_share_one_app(market):
    # when
    results = market.in_threads([moving(1, src=43)] * 8)
    # then
    assert len(set(run_ids(results))) == 8
    assert market.balances() == [100, 8, -8]


# --------------------------------------------------------------------------- 9. profile edit


@both
def test_an_edit_writes_what_the_screen_shows(market, variant):
    # given: 12 changed and made the default, 11 gone, a new one (R9.2 to R9.4)
    patch = ProfilePatch(
        last_name="Lovelace",
        addresses=(
            AddressInput(line1="3 New", city="Busan"),
            stored_address(12, "2 Side", "Daegu"),
        ),
        default_address=0,
    )
    # when
    market.run(variant, editing(patch))
    # then
    ((new, *_),) = market.columns(User, "default_address_id")
    assert market.columns(Address, "line1", "city") == [("2 Side", "Daegu"), ("3 New", "Busan")]
    assert market.rows(Address)[new]["line1"] == "3 New"
    assert market.columns(User, "first_name", "last_name", "version") == [("Ada", "Lovelace", 2)]


def test_deleting_the_default_address_clears_it(market):
    # when: the row pointed at goes in the same commit (R9.4)
    kept = stored_address(12, "2 Side", "Seoul")
    market.run("run", editing(ProfilePatch(addresses=(kept,))))
    # then
    assert market.columns(User, "default_address_id", "version") == [(None, 2)]


def test_a_foreign_address_is_refused(market):
    # when / then
    with pytest.raises(InvalidAddress):
        market.run("run", editing(ProfilePatch(addresses=(stored_address(99, "", ""),))))


def test_of_two_edits_opened_at_one_version_the_second_is_told(market):
    # when: one changes only an address (R9.1, R9.6)
    moved = stored_address(12, "9 Far", "Seoul")
    ended = market.together(
        [editing(ProfilePatch(addresses=(moved,))), editing(ProfilePatch(last_name="X"))]
    )
    # then
    assert errors(ended) == [VersionMismatch]
    assert market.columns(User, "version") == [(2,)]


# --------------------------------------------------------------------------- the exit criterion


@both
@pytest.mark.parametrize(
    "bound", [merging(), moving(30), editing(ProfilePatch(last_name="X"))], ids=["6", "8", "9"]
)
def test_a_run_is_one_load_batch_and_one_commit_batch(market, variant, bound):
    # when
    with round_trips() as sent:
        result = market.run(variant, bound)
    # then
    loading, committing = sent
    assert loading[0] == "BEGIN ISOLATION LEVEL SERIALIZABLE"
    assert "run_claim" in loading[1]
    assert committing[-2] == "COMMIT"
    assert market.claims() == 1
    assert result.token.lsn is not None


# --------------------------------------------------------------------------- the app's connections


def test_an_app_can_run_again_after_it_was_closed(market):
    # when
    market.run("run", moving(1))
    market.run("run_sync", moving(1))
    market.run("run", moving(1))
    # then
    assert market.balances() == [97, 3, 0]


def test_an_app_that_was_not_closed_can_run_in_the_next_event_loop(market):
    # when
    run_in_two_loops(market.app, moving(1))
    # then
    assert market.balances() == [98, 2, 0]


@both
@pytest.mark.parametrize("how", ["with", "close"])
def test_a_closed_app_leaves_no_connection(market, variant, how):
    # when
    leave(market.app, how, variant, moving(1))
    # then
    assert market.connections_left() == 0


def test_aclose_closes_the_connections_of_run_sync_too(market):
    # given
    market.app.run_sync(moving(1))
    # when
    anyio.run(market.app.aclose)
    # then
    assert market.connections_left() == 0


def test_an_event_loop_that_ends_leaves_no_connection(market):
    # when: nobody closes the app
    run_in_two_loops(market.app, moving(1))
    # then
    assert market.connections_left() == 0


def test_an_event_loop_that_ends_during_a_connection_attempt_closes_it():
    # when / then: although the log record of the attempt is kept, as pytest does
    assert end_the_loop_while_connecting()


def test_an_event_loop_that_ends_before_a_connection_has_its_settings_closes_it(
    market, monkeypatch
):
    # given
    monkeypatch.setattr(async_, "SESSION_SETTINGS", WAIT_FOR_THE_LOCK)
    # when
    end_the_loop_while_configuring(market.dsn)
    # then
    assert market.connections_left() == 0


@tasks_left_behind
def test_an_app_can_run_after_a_loop_that_was_closed_without_ending_its_tasks(market):
    # given
    run_in_a_loop_closed_early(market.app, moving(1))
    # when
    market.run("run", moving(1))
    gc.collect()
    # then
    assert market.balances() == [98, 2, 0]


@tasks_left_behind
def test_closing_after_a_loop_that_was_closed_without_ending_its_tasks_is_no_error(market):
    # given
    run_in_a_loop_closed_early(market.app, moving(1))
    # when
    anyio.run(market.app.aclose)
    gc.collect()
    # then
    assert market.run("run", moving(1)).run_id


def test_the_runs_of_an_app_share_its_connections(market):
    # given
    app = market.app_with(pool=Pool(min_size=1, max_size=2))
    # when
    results = market.in_threads([moving(1, src=43)] * 8, app)
    # then
    assert len(set(run_ids(results))) == 8
    assert market.connections() <= 2


@both
def test_a_pool_opens_as_many_connections_as_its_maximum(market, variant):
    # given
    app = market.app_with(pool=Pool(min_size=1, max_size=3))
    # when
    found = most_connections(market, app, variant, moving(1, src=43), runs=8, expected=3)
    # then
    assert found == 3


def test_another_event_loop_closes_nothing(market):
    # when
    refused, connections = connections_after_a_refused_close(market, moving(1))
    # then
    assert isinstance(refused, UsageError)
    assert connections == 2


def test_closing_does_not_hold_the_event_loop():
    # given: a pool for `run_sync` whose thread waits for a server that never answers
    with silent_app(gone_after=1.5) as app:
        error = ended_within(20, partial(app.run_sync, moving(1), timeout="100ms"))
        # when
        longest = anyio.run(aclose_beside_a_ticking_loop, app)
    # then
    assert isinstance(error, RunTimeout)
    assert longest < 0.5


@pytest.mark.thread_unsafe(reason="forks the process")
@both
def test_a_forked_process_opens_connections_of_its_own(market, variant):
    # when
    before, beside = connections_around_a_fork(market, variant, moving(1))
    # then: the parent's still works, too
    assert (before, beside) == (1, 2)
    assert market.balances() == [97, 3, 0]


@pytest.mark.thread_unsafe(reason="forks the process")
@both
def test_a_forked_process_that_closes_the_app_leaves_the_parent_s_connections(market, variant):
    # when
    before, after = connections_around_a_fork(market, variant, moving(1), closing=True)
    # then
    assert (before, after) == (1, 1)
    assert market.balances() == [98, 2, 0]


@pytest.mark.parametrize("ends", ["scope", "task"])
def test_an_app_whose_block_is_cancelled_leaves_no_connection(market, ends):
    # when
    left = connections_after_a_cancelled_block(market, moving(1), ends)
    # then: while the loop goes on
    assert left == 0


def test_event_loops_at_the_same_time_are_refused_and_never_wait_for_each_other(market):
    # when
    ended = market.in_loops([moving(1, src=43)] * 8)
    # then
    refused = messages_of(ended, UsageError)
    assert set(refused) <= {"the app's connections belong to another event loop"}
    assert market.claims() == 8 - len(refused) >= 1


def test_an_event_loop_ends_while_the_app_is_still_connecting():
    # given
    with silent_app() as app:
        # when
        error = ended_within(20, partial(run_in_a_loop, app, moving(1), timeout="200ms"))
    # then
    assert isinstance(error, RunTimeout)


def test_a_database_that_cannot_be_reached_ends_the_run_within_its_budget(market):
    # given
    app = market.unreachable_app()
    # when / then
    with app, pytest.raises(RunTimeout) as raised:
        app.run_sync(moving(1), timeout="200ms")
    assert "Database: cannot connect:" in str(raised.value)
    assert isinstance(raised.value.__cause__, DatabaseError)


@both
def test_a_refused_login_is_named_by_the_error(market, variant):
    # given
    app = market.app_with(user="nobody_knows")
    # when
    with pytest.raises(RunTimeout) as raised:
        run_once(app, variant, moving(1), timeout="1s")
    # then
    assert "nobody_knows" in str(raised.value)


@both
def test_a_check_of_the_database_is_an_error_of_the_run(market, variant):
    # given: a rule only the database knows
    market.execute("ALTER TABLE accounts ADD CONSTRAINT small CHECK (balance_amount > -50)")
    # when / then
    with pytest.raises(CheckViolation, match="small") as raised:
        market.run(variant, moving(60, src=43))
    assert raised.value.usecase == "tests.market.usecases.transfer"


@both
def test_a_run_without_a_key_has_a_uuid7(market, variant):
    # when
    result = market.run(variant, moving(1))
    # then
    assert UUID(result.run_id).version == 7
