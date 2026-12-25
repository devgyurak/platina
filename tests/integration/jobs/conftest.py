"""A shop with payments for every test of this folder (#32)."""

import pytest

from tests.support.bank import PaidShop, fill_bank


@pytest.fixture
def shop(templates):
    with templates.copy(fill_bank) as dsn, PaidShop(dsn) as shop:
        yield shop
