"""``session()`` on real PostgreSQL: release on every path, discard after a lost connection or a
cancellation, per-driver adapters, and ``SessionUnavailable`` (ADR-0013).

The default pool holds one connection, so the next session reuses the connection the previous
one released - or a new one when it was discarded. psycopg_pool cleans up a connection returned
in a transaction itself, with a WARNING; ``pool_warnings`` pins that the driver's release did it
first, so the pool never has to.
"""

import asyncio
from unittest.mock import ANY

import psycopg
import pytest
from psycopg_pool import PoolClosed

from platina.drivers.interface import Completed, SessionUnavailable, StatementResult
from platina.drivers.psycopg._interrupt import GRACE
from tests.support.cancellation import (
    cancel_copy_waiting_on_lock,
    cancel_driver_open,
    cancel_on_a_network_that_does_not_answer,
    cancel_pipeline_waiting_on_lock,
    cancel_while_computing,
    outlast_the_grace,
)
from tests.support.database import ITEM_IDS, create_items, fetch_plain
from tests.support.drivers import (
    Interrupted,
    backend_pid,
    child_adapters,
    fail_inside_session,
    failing_uuid_adapters,
    kept_after,
    leave_after_the_backend_died,
    lose_a_connection,
    note_failure,
    pool_warnings,
    register_upper_text,
    renewed_between_two_losses,
    run_in_session,
    seconds_until_unavailable,
    session_pid,
    terminated_sessions,
    upper_text_adapters,
    why_unavailable,
)
from tests.support.network import network_to
from tests.support.statements import BEGIN, SQL, TERMINATE_OWN_BACKEND, insert_item

UNREACHABLE_DSN = "postgresql://platina:platina@localhost:1/platina"
SELECT_TEXT = SQL("SELECT 'abc'::text")

cancelled_by = pytest.mark.parametrize("how", ["task", "scope"])

# --------------------------------------------------------------------------- release


def test_session_left_with_an_open_transaction_rolls_it_back(driver, database_dsn):
    # given
    create_items(database_dsn)
    # when
    run_in_session(driver, [BEGIN, insert_item(2)])
    # then
    assert fetch_plain(database_dsn, ITEM_IDS) == [(1,)]


def test_session_after_one_left_with_an_open_transaction_starts_outside_it(driver, database_dsn):
    # given: the uncommitted row 2 would be visible inside the old transaction
    create_items(database_dsn)
    run_in_session(driver, [BEGIN, insert_item(2)])
    # when
    reply = run_in_session(driver, [SQL(ITEM_IDS)])
    # then
    assert reply == Completed((StatementResult("SELECT 1", 1, ((1,),), ANY),))


@pytest.mark.parametrize(
    "statements",
    [
        pytest.param([BEGIN, insert_item(2)], id="open-transaction"),
        pytest.param([BEGIN, insert_item(1)], id="aborted-transaction"),
    ],
)
def test_session_left_in_a_transaction_leaves_the_pool_nothing_to_clean(
    driver, database_dsn, caplog, statements
):
    # given
    create_items(database_dsn)
    # when
    run_in_session(driver, statements)
    # then
    assert pool_warnings(caplog.records) == []


def test_session_left_by_an_exception_leaves_the_pool_nothing_to_clean(
    driver, database_dsn, caplog
):
    # given
    create_items(database_dsn)
    # when
    with pytest.raises(Interrupted):
        fail_inside_session(driver, [BEGIN, insert_item(2)], Interrupted("use case raised"))
    # then
    assert pool_warnings(caplog.records) == []


def test_session_after_an_aborted_transaction_reuses_the_connection(driver, database_dsn):
    # given
    create_items(database_dsn)
    with driver.session() as session:
        aborted_pid = backend_pid(session)
        session.pipeline([BEGIN, insert_item(1)])
    # when
    with driver.session() as session:
        pid = backend_pid(session)
        reply = session.pipeline([BEGIN, insert_item(2)])
    # then
    assert (pid, type(reply)) == (aborted_pid, Completed)


def test_session_left_by_an_exception_reraises_that_exception(driver, database_dsn):
    # given
    create_items(database_dsn)
    error = Interrupted("use case raised")
    # when / then
    with pytest.raises(Interrupted) as raised:
        fail_inside_session(driver, [BEGIN, insert_item(2)], error)
    assert raised.value is error


def test_session_left_by_an_exception_rolls_back(driver, database_dsn):
    # given
    create_items(database_dsn)
    with pytest.raises(Interrupted):
        fail_inside_session(driver, [BEGIN, insert_item(2)], Interrupted("use case raised"))
    # when
    rows = fetch_plain(database_dsn, ITEM_IDS)
    # then
    assert rows == [(1,)]


def test_session_left_by_an_exception_returns_its_connection(database_dsn, drivers):
    # given: one connection at most, a short wait - a connection not given back times out
    driver = drivers.open(database_dsn, max_size=1, timeout=2.0)
    create_items(database_dsn)
    raised_pid = session_pid(driver)
    with pytest.raises(Interrupted):
        fail_inside_session(driver, [BEGIN, insert_item(2)], Interrupted("use case raised"))
    # when
    pid = session_pid(driver)
    # then
    assert pid == raised_pid


def test_session_whose_rollback_fails_on_release_discards_the_connection(driver, database_dsn):
    # given
    create_items(database_dsn)
    # when: leaving runs the release's ROLLBACK on a dead connection - and raises nothing
    terminated_pid = leave_after_the_backend_died(driver, database_dsn, [BEGIN, insert_item(2)])
    # then: the next session works, on a new connection
    assert session_pid(driver) != terminated_pid


def test_session_whose_rollback_fails_on_release_commits_nothing(driver, database_dsn):
    # given
    create_items(database_dsn)
    # when
    leave_after_the_backend_died(driver, database_dsn, [BEGIN, insert_item(2)])
    # then
    assert fetch_plain(database_dsn, ITEM_IDS) == [(1,)]


def test_session_reuses_the_released_connection(driver):
    # given
    first_pid = session_pid(driver)
    # when
    pid = session_pid(driver)
    # then
    assert pid == first_pid


# --------------------------------------------------------------------------- discard


def test_session_after_a_lost_connection_gets_a_new_backend(driver):
    # given: leaving the session after Lost raises nothing
    with driver.session() as session:
        lost_pid = backend_pid(session)
        session.pipeline([TERMINATE_OWN_BACKEND])
    # when
    pid = session_pid(driver)
    # then
    assert pid != lost_pid


@cancelled_by
def test_async_pipeline_cancelled_while_running_raises_cancelled_error(database_dsn, how):
    # when
    scenario = cancel_pipeline_waiting_on_lock(database_dsn, how)
    # then
    assert type(scenario.outcome) is asyncio.CancelledError


@cancelled_by
def test_async_session_after_a_cancelled_pipeline_runs_statements(database_dsn, how):
    # when
    scenario = cancel_pipeline_waiting_on_lock(database_dsn, how)
    # then
    assert scenario.next_reply == Completed((StatementResult("SELECT 1", 1, ((1,),), ANY),))


@cancelled_by
def test_async_session_after_a_cancelled_pipeline_reuses_the_cancelled_connection(
    database_dsn, how
):
    # when: psycopg cancels the query on the server and drains it, leaving the connection idle
    scenario = cancel_pipeline_waiting_on_lock(database_dsn, how)
    # then: so the release returns it to the pool rather than discarding it (psycopg 3.3 fact)
    assert scenario.next_pid == scenario.cancelled_pid


@cancelled_by
def test_a_cancelled_copy_ends_on_the_server_and_leaves_the_connection(database_dsn, how):
    # given
    create_items(database_dsn)
    # when
    scenario = cancel_copy_waiting_on_lock(database_dsn, how)
    # then
    assert type(scenario.outcome) is asyncio.CancelledError
    assert scenario.next_pid == scenario.cancelled_pid
    assert fetch_plain(database_dsn, ITEM_IDS) == [(1,)]


@cancelled_by
def test_a_session_cancelled_between_two_statements_is_rolled_back_and_kept(database_dsn, how):
    # when
    scenario = cancel_while_computing(database_dsn, how)
    # then
    assert type(scenario.outcome) is asyncio.CancelledError
    assert scenario.next_pid == scenario.cancelled_pid


def test_a_round_trip_that_outlasts_the_grace_ends_as_a_cancellation():
    # when
    outcome = outlast_the_grace()
    # then: with every supported anyio, and not as an error of the driver
    assert type(outcome) is asyncio.CancelledError


@cancelled_by
def test_a_cancellation_does_not_wait_long_for_a_server_that_cannot_answer(database_dsn, how):
    # when
    arrived, seconds = cancel_on_a_network_that_does_not_answer(database_dsn, how)
    # then: the grace of the driver, with room for a busy machine
    assert arrived
    assert seconds < GRACE + 3


def test_async_driver_open_cancelled_while_connecting_raises_cancelled_error():
    # when
    scenario = cancel_driver_open()
    # then
    assert type(scenario.outcome) is asyncio.CancelledError


def test_async_driver_open_cancelled_while_connecting_closes_the_pool():
    # when
    scenario = cancel_driver_open()
    # then: an open pool would make session() wait for its timeout instead
    assert type(scenario.session_error_cause()) is PoolClosed


# --------------------------------------------------------------------------- adapters


def test_session_uses_the_loaders_registered_on_the_driver_adapters(database_dsn, drivers):
    # given
    configured = drivers.open(database_dsn, adapters=upper_text_adapters())
    # when
    reply = run_in_session(configured, [SELECT_TEXT])
    # then
    assert reply == Completed((StatementResult("SELECT 1", 1, (("ABC",),), ANY),))


def test_session_ignores_loaders_registered_after_the_driver_was_built(database_dsn, drivers):
    # given: min_size=0, so the session's connection is made after the registration - a
    # connection copies its map when it connects, so only a map copied at construction hides it
    adapters = child_adapters()
    configured = drivers.open(database_dsn, min_size=0, max_size=1, adapters=adapters)
    register_upper_text(adapters)
    # when
    reply = run_in_session(configured, [SELECT_TEXT])
    # then
    assert reply == Completed((StatementResult("SELECT 1", 1, (("abc",),), ANY),))


def test_session_driver_adapters_leave_the_global_adapters_unchanged(database_dsn, drivers):
    # given
    configured = drivers.open(database_dsn, adapters=upper_text_adapters())
    run_in_session(configured, [SELECT_TEXT])
    # when
    rows = fetch_plain(database_dsn, "SELECT 'abc'::text")
    # then
    assert rows == [("abc",)]


# --------------------------------------------------------------------------- unavailable


def test_driver_opened_on_an_unreachable_server_raises_session_unavailable(drivers):
    # when / then: opening waits for min_size=1 connection, at most the timeout
    with pytest.raises(SessionUnavailable) as raised:
        drivers.open(UNREACHABLE_DSN, timeout=0.5)
    assert isinstance(raised.value.fault.cause, psycopg.Error)


def test_session_on_an_unreachable_server_raises_session_unavailable(drivers):
    # given: no connection at open (min_size=0), a short wait for one
    unreachable = drivers.open(UNREACHABLE_DSN, min_size=0, max_size=1, timeout=0.5)
    # when / then
    with pytest.raises(SessionUnavailable) as raised, unreachable.session():
        pass
    assert isinstance(raised.value.fault.cause, psycopg.Error)
    assert raised.value.fault.sqlstate is None


def test_a_session_waits_no_longer_than_it_is_told(drivers, database_dsn):
    # given: one connection, lent
    small = drivers.open(database_dsn, max_size=1)
    # when
    with small.session():
        seconds = seconds_until_unavailable(small, 0.05)
    # then: far below the driver's own 30 s
    assert seconds < 10


def test_after_a_lost_connection_the_pool_replaces_the_others_that_died(drivers, database_dsn):
    # given
    source = drivers.open(database_dsn, min_size=3)
    terminated_sessions(source, database_dsn, 3)
    # when
    reply = run_in_session(source, [SELECT_TEXT])
    # then
    assert isinstance(reply, Completed)


def test_after_a_lost_connection_the_next_session_does_not_wait_for_the_network(
    drivers, database_dsn
):
    # given: the pool has idle connections that nobody answers for
    with network_to(database_dsn) as network:
        source = drivers.open(network.dsn, min_size=3)
        lose_a_connection(source)
        network.stop_answering()
        # when
        seconds = seconds_until_unavailable(source, 0.2)
    # then
    assert seconds < 10


@pytest.mark.parametrize(
    ("loses", "kept"),
    [(TERMINATE_OWN_BACKEND, 0), (SQL("SELECT gen_random_uuid()"), 1)],
    ids=["the server ends it", "the driver closes it"],
)
def test_only_a_connection_that_broke_renews_the_pool(drivers, database_dsn, loses, kept):
    # given: a loader that fails after its statement ran, which leaves the state unknown
    adapters = failing_uuid_adapters("init", "ValueError")
    source = drivers.open(database_dsn, min_size=2, adapters=adapters)
    # when / then
    assert kept_after(source, loses) == kept


def test_connections_lent_before_the_pool_was_renewed_do_not_renew_it_again(drivers, database_dsn):
    # given: two connections die while both are lent
    source = drivers.open(database_dsn, min_size=2)
    # when
    fresh, lent = renewed_between_two_losses(source, database_dsn)
    # then: the connection made after the first loss is still in the pool
    assert fresh in lent


def test_an_old_failure_to_connect_is_not_why_the_pool_is_empty(drivers, database_dsn):
    # given: the pool has connected again since
    source = drivers.open(database_dsn, max_size=1)
    note_failure(source, "yesterday")
    # when
    with source.session():
        message = why_unavailable(source, 0.05)
    # then
    assert "yesterday" not in message
