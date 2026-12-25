"""Spike 0015, last question: what does an ``app.run`` do on a server without room for SSI?

20 idle SERIALIZABLE transactions have read ``accounts``. Transfers run one after another until
one cannot commit; then one runs while the 20 transactions end 15 ms after it began.

    PYTHONPATH=. uv run python spikes/0015-ssi-out-of-memory/app.py
"""

import threading
from decimal import Decimal

import common

from platina import App, Observer, RetryExhausted, RunReport
from tests.market.models import Account, Money
from tests.market.usecases import transfer
from tests.support.commits import key
from tests.support.market import fill_market


class Attempts(Observer):
    def __init__(self) -> None:
        self.last: RunReport | None = None

    def run_ended(self, report: RunReport) -> None:
        self.last = report


def main() -> None:
    common.start()
    seen = Attempts()
    fill_market(common.dsn())
    app = App(dsn=common.dsn(), modules=["tests.market"], plugins=[seen])
    app.seal()
    readers = [common.connect() for _ in range(20)]
    for one in readers:
        one.execute(common.SERIALIZABLE)
        one.execute("SELECT count(*) FROM accounts").fetchone()

    def move(src: int, dst: int) -> None:
        one = Money(amount=Decimal(1))
        app.run_sync(transfer.bind(Account.ref(key(src)), Account.ref(key(dst)), one))

    done = 0
    try:
        while done < 4000:
            move(*((41, 42) if done % 2 == 0 else (42, 41)))
            done += 1
    except RetryExhausted as error:
        print(f"after {done} transfers:\n{error}\n{seen.last}\n")
    threading.Timer(0.015, lambda: [one.rollback() or one.close() for one in readers]).start()
    move(41, 42)
    print(f"while the readers ended: {seen.last}")
    common.remove()


if __name__ == "__main__":
    main()
