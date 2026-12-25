"""What ``app.query`` and ``app.read`` refuse before they open a connection (#24)."""

from typing import Any

import anyio
import pytest

from platina import App, UsageError, raw
from tests.market.reading import OrderSummary
from tests.support.loads import shop
from tests.support.queries import begin_read, stranger_query

QUERY = raw(OrderSummary, t"SELECT 1")
WRONG: Any = "weekly"


@pytest.fixture
def app():
    made = App(dsn="postgresql://nobody@nowhere/none", modules=["tests.market"])
    made.seal()
    return made


def test_a_query_before_seal_says_what_to_call():
    # given
    unsealed = App(dsn="", modules=["tests.market"])
    # when / then
    with pytest.raises(UsageError, match=r"call `app\.seal\(\)` once, at startup"):
        unsealed.query_sync(QUERY)
    with pytest.raises(UsageError, match=r"call `app\.seal\(\)` once, at startup"):
        begin_read(unsealed, "snapshot")


def test_what_is_no_query_is_refused(app):
    # when / then
    with pytest.raises(UsageError, match=r"app\.query was given StepResult, not a query"):
        anyio.run(app.query, shop("").act())


def test_an_entity_of_another_app_names_the_option(app):
    # when / then
    with pytest.raises(UsageError, match=r"which is not an entity of this app") as caught:
        app.query_sync(stranger_query())
    assert "modules=" in str(caught.value)


@pytest.mark.parametrize("consistency", [WRONG, "statement", None])
def test_a_consistency_that_does_not_exist_is_refused(app, consistency):
    # when / then
    with pytest.raises(UsageError, match="is not a consistency of a read"):
        begin_read(app, consistency)
