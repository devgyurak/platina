"""A market for every test of this folder (#21)."""

import pytest

from tests.support.market import Market, fill_market


@pytest.fixture
def market(templates):
    with templates.copy(fill_market) as dsn, Market(dsn) as market:
        yield market
