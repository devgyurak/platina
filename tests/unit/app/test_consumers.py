"""``app.work`` and ``app.catch_up`` before anything reaches a database (#31)."""

import anyio
import pytest

from platina import App, UsageError
from tests.support.event_log import MARKET, seen
from tests.support.projections import paid, upserts


@pytest.fixture
def app():
    """The market's app, sealed."""
    app = App(dsn="", modules=["tests.market"])
    app.seal()
    return app


@pytest.mark.parametrize("name", ["work", "catch_up"])
def test_an_app_that_is_not_sealed_consumes_nothing(name):
    # given
    app = App(dsn="", modules=["tests.market"])
    # when / then
    with pytest.raises(UsageError, match="the app is not sealed"):
        anyio.run(getattr(app, name))


@pytest.mark.parametrize("name", ["work", "catch_up"])
def test_an_app_without_an_async_projection_has_nothing_to_consume(name):
    # given
    app = App(dsn="", modules=["tests.market.models"])
    app.seal()
    # when / then
    with pytest.raises(UsageError, match="has no async projection"):
        anyio.run(getattr(app, name))


def test_a_poll_that_is_no_duration_is_refused_by_its_name(app):
    # when / then
    with pytest.raises(UsageError, match="poll='often' is not a duration"):
        anyio.run(lambda: app.work(poll="often"))


def test_a_run_leaves_the_async_projections_alone():
    # when
    (written,) = upserts(MARKET, seen(21), paid(21, 1, 5))
    # then
    assert written.entity.table == "user_spending"
