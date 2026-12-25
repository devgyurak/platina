"""What ``app.run`` refuses before it opens a connection, and the options of a run (#21)."""

from datetime import timedelta
from typing import Any

import anyio
import pytest

from platina import REPEATABLE_READ, SERIALIZABLE, App, Pool, Retry, TxDefaults, UsageError
from platina.app.config import settings_of
from platina.core.plan.options import run_options
from tests.market.models import Account, Money
from tests.market.usecases import transfer
from tests.support.commits import key
from tests.support.loads import shop
from tests.support.market import Recorder, Waiting, waiting_later

ONCE = Retry(max_attempts=1)
WRONG: Any = "wrong"


DSN = "postgresql://nobody@nowhere/none"


def market():
    return App(dsn=DSN, modules=["tests.market"])


def moving(amount):
    return transfer.bind(
        src=Account.ref(key(1)), dst=Account.ref(key(2)), amount=Money(amount=amount)
    )


def test_a_run_before_seal_says_what_to_call():
    # when / then
    with pytest.raises(UsageError, match=r"call `app\.seal\(\)` once, at startup"):
        market().run_sync(moving(1))


def test_a_use_case_that_is_not_the_apps_names_the_option():
    # given
    app = market()
    app.seal()
    stranger = shop("").act.bind()
    # when / then
    with pytest.raises(UsageError, match=r"list its module.*modules"):
        app.run_sync(stranger)


@pytest.mark.parametrize("plugins", [None, Recorder(), iter([Recorder()])])
def test_what_is_no_list_of_plugins_is_refused(plugins):
    # when / then
    with pytest.raises(UsageError, match=r"App\(plugins=\.\.\.\) is not a list"):
        App(dsn=DSN, modules=["tests.market"], plugins=plugins)


@pytest.mark.parametrize("plugin", [Waiting(), Recorder, object(), waiting_later()])
def test_a_plugin_that_could_not_be_called_is_refused(plugin):
    # when / then
    with pytest.raises(UsageError, match="which is not an Observer"):
        App(dsn=DSN, modules=["tests.market"], plugins=[plugin])


def test_a_use_case_that_is_not_bound_is_refused_by_the_async_run_too():
    # given
    app = market()
    app.seal()
    # when / then
    with pytest.raises(UsageError, match="not a bound use case"):
        anyio.run(app.run, WRONG)


@pytest.mark.parametrize("timeout", ["2", "0s", 3])
def test_a_timeout_that_is_no_duration_is_refused(timeout):
    # given
    app = market()
    app.seal()
    # when / then
    with pytest.raises(UsageError, match="timeout"):
        app.run_sync(moving(1), timeout=timeout)


@pytest.mark.parametrize(
    ("stated", "call", "expected"),
    [
        ((None, None, None), None, (REPEATABLE_READ, ONCE, timedelta(seconds=9))),
        ((SERIALIZABLE, Retry(), "2s"), None, (SERIALIZABLE, Retry(), timedelta(seconds=2))),
        ((None, None, "2s"), "50ms", (REPEATABLE_READ, ONCE, timedelta(milliseconds=50))),
    ],
)
def test_the_call_goes_before_the_use_case_and_the_use_case_before_the_app(stated, call, expected):
    # given
    defaults = TxDefaults(isolation=REPEATABLE_READ, retry=ONCE, timeout="9s")
    # when
    settings = settings_of(defaults, run_options(*stated), call)
    # then
    assert (settings.isolation, settings.retry, settings.budget) == expected


def test_without_a_timeout_a_run_has_no_budget():
    # when / then
    assert settings_of(TxDefaults(), run_options(None, None, None), None).budget is None


@pytest.mark.parametrize(
    "make",
    [
        lambda: TxDefaults(timeout="soon"),
        lambda: TxDefaults(isolation=WRONG),
        lambda: TxDefaults(retry=WRONG),
        lambda: Pool(min_size=-1),
        lambda: Pool(max_size=0),
        lambda: Pool(min_size=5, max_size=4),
        lambda: Pool(max_size=WRONG),
        lambda: Pool(min_size=WRONG),
        lambda: Pool(max_size=True),
        lambda: TxDefaults(isolation=None),  # pyright: ignore[reportArgumentType]
        lambda: TxDefaults(retry=None),  # pyright: ignore[reportArgumentType]
        lambda: App(dsn=DSN, modules=["shop"], pool=WRONG),
        lambda: App(dsn=DSN, modules=["shop"], defaults=WRONG),
    ],
)
def test_a_wrong_option_is_refused_when_it_is_written(make):
    # when / then
    with pytest.raises(UsageError):
        make()


def test_a_pool_keeps_one_connection_and_opens_at_most_ten():
    # when / then
    assert (Pool().min_size, Pool().max_size) == (1, 10)


@pytest.mark.parametrize("dsn", [None, 5, "s3cret host", "postgresql://u:s3cret@[h/d"])
def test_a_wrong_dsn_is_refused_without_repeating_it(dsn):
    # when
    with pytest.raises(UsageError, match="not a PostgreSQL connection string") as raised:
        App(dsn=dsn, modules=["shop"])
    # then: it may hold a password
    assert "s3cret" not in str(raised.value)
    assert raised.value.__suppress_context__
