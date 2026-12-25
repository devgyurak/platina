"""The time before which something is old enough to go (design 4.6), by the clock of the database."""

from datetime import UTC, datetime, timedelta

import pytest

from platina.drivers.interface import Completed, StatementResult
from platina.migrate.expiry import _ago
from tests.support.runners import Script, SyncScripted

NOW = datetime(2001, 2, 3, 4, 5, 6, tzinfo=UTC)
"""Not what the clock of this machine says."""


@pytest.mark.parametrize(
    ("age", "before"),
    [
        (timedelta(days=1), datetime(2001, 2, 2, 4, 5, 6, tzinfo=UTC)),
        (timedelta.max, datetime(1970, 1, 1, tzinfo=UTC)),
    ],
    ids=["a day", "longer than there is a calendar"],
)
def test_an_age_is_counted_back_from_the_clock_of_the_database(age, before):
    # given
    session = SyncScripted(Script(Completed((StatementResult("SELECT 1", 1, ((NOW,),)),))))
    # when / then
    assert _ago(session, "platina expire-events", age) == before
