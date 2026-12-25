"""What ``app.run`` takes as an idempotency key, before it opens a connection (#22)."""

import pytest

from platina import App, UsageError
from tests.support.market import moving


@pytest.mark.parametrize("key", ["", "x" * 256, "a\nb", "a\x00", "\ud800", 7])
def test_a_key_the_database_could_not_hold_is_refused(key):
    # given
    app = App(dsn="postgresql://nobody@nowhere/none", modules=["tests.market"])
    app.seal()
    # when / then
    with pytest.raises(UsageError, match="text of 1 to 255 printable characters"):
        app.run_sync(moving(1), idempotency_key=key)
