"""Spike 0016: what the prototype costs (throwaway; see the write-up)."""

import ast
import inspect
import io
import json
import multiprocessing
import socket
import statistics
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import timeit
import tokenize
from collections import deque
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import mutable
import psycopg
from psycopg.conninfo import make_conninfo

from platina import App, Changes, Pool, chain, step
from platina.drivers.interface import Completed
from tests.market import usecases as market_uc
from tests.market.models import Account, Item, Money, Order, OrderStatus
from tests.support.commits import key
from tests.support.database import fresh_database
from tests.support.market import fill_market
from tests.support.venue import buying, fill_venue
from tests.venue import usecases as venue_uc
from tests.venue.models import Booking, BookingStatus, Coupon, Customer

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
SERVER = "postgresql://platina:platina@localhost:26433/platina"
RUNS = 200


def save(name, data):
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{name}.json").write_text(json.dumps(data, indent=1))


# --------------------------------------------------------------------------- 1. round trips


def proxy(ready, delay):
    """Forward TCP to the durable database; each direction delivers ``delay`` seconds late."""

    def pump(source, sink):
        queue, more = deque(), threading.Semaphore(0)

        def deliver():
            while True:
                more.acquire()
                due, data = queue.popleft()
                wait = due - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                if not data:
                    sink.close()
                    return
                try:
                    sink.sendall(data)
                except OSError:
                    return

        threading.Thread(target=deliver, daemon=True).start()
        while True:
            try:
                data = source.recv(65536)
            except OSError:
                data = b""
            queue.append((time.perf_counter() + delay, data))
            more.release()
            if not data:
                return

    listener = socket.create_server(("127.0.0.1", 0))
    ready.put(listener.getsockname()[1])
    while True:
        client, _ = listener.accept()
        server = socket.create_connection(("127.0.0.1", 26433))
        for one in (client, server):
            one.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        threading.Thread(target=pump, args=(client, server), daemon=True).start()
        threading.Thread(target=pump, args=(server, client), daemon=True).start()


@contextmanager
def slow_server(dsn, rtt_ms):
    ready = multiprocessing.Queue()
    process = multiprocessing.Process(target=proxy, args=(ready, rtt_ms / 2000), daemon=True)
    process.start()
    try:
        yield make_conninfo(dsn, host="127.0.0.1", port=ready.get())
    finally:
        process.terminate()


class Counting:
    """The app's connections, counting round trips; ``split`` sends each statement alone."""

    def __init__(self, inner, split):
        self.inner, self.split, self.trips, self.statements = inner, split, 0, 0

    def for_sync(self):
        return Source(self, self.inner.for_sync())

    def close(self):
        self.inner.close()


class Source:
    def __init__(self, count, inner):
        self.count, self.inner = count, inner

    @contextmanager
    def session(self, max_wait=None, /):
        with self.inner.session(max_wait) as session:
            yield Session(self.count, session)


class Session:
    def __init__(self, count, inner):
        self.count, self.inner = count, inner

    def pipeline(self, statements, /):
        self.count.statements += len(statements)
        if not self.count.split:
            self.count.trips += 1
            return self.inner.pipeline(statements)
        results = []
        for one in statements:
            self.count.trips += 1
            reply = self.inner.pipeline([one])
            assert isinstance(reply, Completed), reply
            results += reply.results
        return Completed(tuple(results))


def measured_rtt(dsn):
    """What a round trip takes through the proxy: ``time.sleep`` ends late."""
    times = []
    with psycopg.connect(dsn, autocommit=True) as conn:
        for _ in range(60):
            start = time.perf_counter()
            conn.execute("SELECT 1")
            times.append((time.perf_counter() - start) * 1000)
    return round(statistics.median(times), 2)


def transferring(n):
    one, two = Account.ref(key(41)), Account.ref(key(42))
    src, dst = (one, two) if n % 2 == 0 else (two, one)
    return market_uc.transfer.bind(src, dst, Money(amount=Decimal(1), currency="KRW"))


def fill_checkout(dsn):
    """Repeatable: the coupon takes nothing off, and the customer can always pay."""
    fill_venue(dsn)
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE coupons SET rate = 0")
        conn.execute("UPDATE customers SET balance = 1000000")


CASES = {
    "transfer": ("tests.market", fill_market, transferring),
    "checkout": ("tests.venue", fill_checkout, lambda n: buying(11, "ten")),
}


def trips():
    found = []
    for name, (module, fill, bound) in CASES.items():
        with fresh_database(SERVER) as dsn:
            fill(dsn)
            for rtt in (0, 1, 10, 75):
                for split in (False, True):
                    with slow_server(dsn, rtt) as slow:
                        real = measured_rtt(slow)
                        app = App(dsn=slow, modules=[module], pool=Pool(max_size=1))
                        app.seal()
                        count = app._connections = Counting(app._connections, split)
                        for n in range(4):
                            app.run_sync(bound(n))
                        count.trips = count.statements = 0
                        times = []
                        runs = RUNS if rtt < 75 else 40
                        for n in range(runs):
                            start = time.perf_counter()
                            app.run_sync(bound(n))
                            times.append((time.perf_counter() - start) * 1000)
                        app.close()
                    times.sort()
                    row = {
                        "case": name,
                        "rtt": rtt,
                        "measured_rtt": real,
                        "split": split,
                        "trips": count.trips / runs,
                        "statements": count.statements / runs,
                        "p50": round(times[len(times) // 2], 2),
                        "p95": round(times[int(len(times) * 0.95)], 2),
                    }
                    print(row, flush=True)
                    found.append(row)
    save("trips", found)


# --------------------------------------------------------------------------- 2. overhead


def best(function, seconds=0.2):
    """Microseconds per call: the best of 7."""
    timer = timeit.Timer(function)
    number = max(1, timer.autorange()[0])
    return min(timer.repeat(7, number)) / number * 1e6


def market_rows():
    won = lambda n: Money(amount=Decimal(n), currency="KRW")  # noqa: E731

    def item(variant, quantity, position):
        return Item.stub(variant=variant, quantity=quantity, price=won(5), position=position)

    def order(*items):
        return Order.stub(
            status=OrderStatus.PENDING, total=won(0), user_id=None, items=list(items), version=1
        )

    src = order(item("tea", 1, 0), item("jam", 2, 1))
    dst = order(item("tea", 3, 0), item("rye", 1, 1))
    accounts = (Account.stub(balance=won(100)), Account.stub(balance=won(0)))
    return src, dst, accounts, won


@step
def set_balance(account: Account, to: Money) -> Changes:
    return account.set(Account.balance.to(to))


def overhead():
    src, dst, (one, two), won = market_rows()
    booking = Booking.stub(customer_id=key(1), status=BookingStatus.PENDING, total=Decimal(50))
    coupon = Coupon.stub(
        code="ten",
        rate=Decimal("0.1"),
        active=True,
        usage_limit=None,
        used=0,
        once_per_customer=False,
        single_use=False,
    )
    customer = Customer.stub(balance=Decimal(100))
    m = mutable
    plain = m.Account(1, m.Money(Decimal(100)))

    def m_order(*items):
        return m.Order(1 + len(items), "pending", m.Money(Decimal(0)), None, list(items))

    def m_merge():
        a = m_order(m.Item("tea", 1, m.Money(5), 0), m.Item("jam", 2, m.Money(5), 1))
        b = m_order(m.Item("tea", 3, m.Money(5), 0), m.Item("rye", 1, m.Money(5), 1))
        b.id = 9
        m.merge(m.Session(), a, b, None)

    def m_transfer():
        m.transfer(
            m.Session(),
            m.Account(1, m.Money(Decimal(100))),
            m.Account(2, m.Money(Decimal(0))),
            m.Money(Decimal(4)),
        )

    def m_checkout():
        m.checkout(
            m.Session(),
            m.Booking(1, 1, "pending", Decimal(50)),
            m.Coupon(1, Decimal("0.1")),
            m.Customer(1, Decimal(100)),
            [],
        )

    four = won(4)
    singles = {
        "read, dataclass": best(lambda: plain.allow_overdraft),
        "read, snapshot": best(lambda: one.balance),
        "an empty lambda": best(lambda: None),
        "one .set of one column": best(lambda: one.set(Account.balance.to(four))),
    }

    @step
    def read_a_view(account: Account) -> Changes:
        with chain(account) as (c, view):
            singles["read, chain view"] = best(lambda: view.balance)
        return c.changes

    read_a_view(one)

    @step
    def one_step(account: Account) -> Changes:
        with chain(account) as (c, account):
            c.run(set_balance, account, four)
        return c.changes

    @step
    def two_steps(account: Account) -> Changes:
        with chain(account) as (c, account):
            c.run(set_balance, account, four)
            c.run(set_balance, account, four)
        return c.changes

    singles["a step called directly"] = best(lambda: set_balance(one, four))
    singles["a chain of one step"] = best(lambda: one_step(one))
    singles["a chain of two steps"] = best(lambda: two_steps(one))
    whole = {
        "transfer": (best(lambda: market_uc.transfer(one, two, four)), best(m_transfer)),
        "merge": (best(lambda: market_uc.merge(src, dst, None)), best(m_merge)),
        "checkout": (
            best(lambda: venue_uc.checkout(booking, coupon, customer, [])),
            best(m_checkout),
        ),
    }
    for name, value in singles.items():
        print(f"{name:28} {value:8.3f} us")
    for name, (ours, theirs) in whole.items():
        print(f"{name:12} {ours:8.1f} us   mutable {theirs:6.1f} us")
    runs = client()
    save("overhead", {"singles": singles, "whole": whole, "client": runs})


def client():
    """What a whole command costs the client, without added latency."""
    found = {}
    for name, (module, fill, bound) in CASES.items():
        with fresh_database(SERVER) as dsn:
            fill(dsn)
            app = App(dsn=dsn, modules=[module], pool=Pool(max_size=1))
            app.seal()
            for n in range(20):
                app.run_sync(bound(n))
            wall, cpu = [], []
            for _ in range(5):
                a, b = time.perf_counter(), time.process_time()
                for n in range(RUNS):
                    app.run_sync(bound(n))
                wall.append((time.perf_counter() - a) / RUNS * 1e6)
                cpu.append((time.process_time() - b) / RUNS * 1e6)
            app.close()
        found[name] = {"wall_us": sorted(wall), "cpu_us": sorted(cpu)}
        print(name, "wall", round(statistics.median(wall)), "cpu", round(statistics.median(cpu)))
    return found


# --------------------------------------------------------------------------- 3. loads


def loads():
    app = App(dsn="", modules=["tests.market", "tests.venue", "folds"])
    for name, record in sorted(app.seal().usecases.items()):
        stages = [[type(load).__name__ for load in stage] for stage in record.loads.stages]
        print(name, len(stages), stages)


# --------------------------------------------------------------------------- 4. verbosity

SKIP = {
    tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT,
    tokenize.ENDMARKER,
}  # fmt: skip


def size(function, *, body):
    source = textwrap.dedent(inspect.getsource(function))
    if body:
        node = ast.parse(source).body[0]
        lines = source.splitlines()[node.body[0].lineno - 1 :]
        source = textwrap.dedent("\n".join(lines) + "\n")
    tokens = [
        one
        for one in tokenize.generate_tokens(io.StringIO(source).readline)
        if one.type not in SKIP
    ]
    return (
        len(tokens),
        len([line for line in source.splitlines() if line.strip()]),
        len("".join(one.string for one in tokens)),
    )


def verbosity():
    pairs = {
        "transfer": (market_uc.transfer.__platina_function__, mutable.transfer),
        "merge": (market_uc.merge.__platina_function__, mutable.merge),
        "apply_coupon": (venue_uc.apply_coupon.__platina_function__, mutable.apply_coupon),
        "pay": (venue_uc.pay.__platina_function__, mutable.pay),
        "checkout": (venue_uc.checkout.__platina_function__, mutable.checkout),
    }
    total = [[0, 0, 0], [0, 0, 0]]
    for name, (ours, theirs) in pairs.items():
        a, b = size(ours, body=True), size(theirs, body=True)
        for side, one in zip(total, (a, b), strict=True):
            for at, value in enumerate(one):
                side[at] += value
        print(
            f"{name:14} tokens {a[0]:4} / {b[0]:4}  lines {a[1]:3} / {b[1]:3}  chars {a[2]:5} / {b[2]:5}"
        )
    a, b = total
    print("total", a, b, [round(x / y, 2) for x, y in zip(a, b, strict=True)])


# --------------------------------------------------------------------------- 5. seal

MODULE = """
from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated
from platina import (INJECTED, Changes, Check, Col, Entity, Finder, Id, Index, Load, Now, Owned,
    Profile, Repository, RowSet, column, invariant, owns_many, parent_fk, pk, usecase, version_column)

class Order(Entity, table="orders_{n}", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    number: Col[str] = column(unique=True, length=20)
    total: Col[Decimal]
    note: Col[str | None]
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id, order_by=lambda: Item.position)
    version: Col[int] = version_column()

    class Meta:
        indexes = (Index(lambda: (Order.total, Order.number)),)
        checks = (Check(lambda: Order.total >= Decimal(0)),)

    @invariant(fields=lambda: (Order.total,))
    def positive(self) -> bool:
        return self.total >= 0

class Item(Entity, table="items_{n}"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    price: Col[Decimal]
    position: Col[int]

class Orders(Repository[Order]):
    by_number = Finder(Order.number)
    with_items = Profile(Order.items)

orders = Orders()
type Full = Annotated[Order, orders.with_items]

def same_total(order: Order) -> RowSet[Order]:
    return Order.where(Order.total == order.total, Order.id != order.id)

same_load = Load.after(same_total).load(Order.items)
"""
USECASE = """
@usecase
def change_{i}({params}, amount: Decimal, now: Now = INJECTED) -> Changes:
    return order.set(Order.total.to(amount))
"""
PARAMS = ("order: Full", "order: Order", "order: Full, other: Order", "order: Order, other: Full",
          "order: Full, same: Annotated[Sequence[Order], same_load] = INJECTED")  # fmt: skip
CHILD = """
import importlib, json, sys, time
from platina import App
names = [f"shop.m{n}" for n in range(int(sys.argv[1]))]
a = time.perf_counter()
for name in names: importlib.import_module(name)
b = time.perf_counter()
app = App(dsn="", modules=names)
app.seal()
c = time.perf_counter()
print(json.dumps([(b - a) * 1000, (c - b) * 1000]))
"""


def module(n):
    text = MODULE.replace("{n}", str(n))
    for i, params in enumerate(PARAMS):
        if "INJECTED" in params:
            head, tail = params.split(", same", 1)
            use = USECASE.replace(
                "{params}, amount: Decimal,", f"{head}, amount: Decimal, same{tail},"
            )
        else:
            use = USECASE.replace("{params}", params)
        text += use.replace("{i}", str(i))
    return text


def seal():
    found = {}
    with tempfile.TemporaryDirectory() as folder:
        shop = Path(folder) / "shop"
        shop.mkdir()
        (shop / "__init__.py").write_text("")
        for n in range(200):
            (shop / f"m{n}.py").write_text(module(n))
        for usecases in (50, 200, 500, 1000):
            times = []
            for _ in range(6):  # the first writes the .pyc files
                done = subprocess.run(
                    [sys.executable, "-c", CHILD, str(usecases // 5)],
                    cwd=folder, capture_output=True, text=True, check=True,
                )  # fmt: skip
                times.append(json.loads(done.stdout))
            found[usecases] = times[1:]
            imports, seals = zip(*times[1:], strict=True)
            print(usecases, "import", [round(x) for x in sorted(imports)], "seal",
                  [round(x) for x in sorted(seals)], flush=True)  # fmt: skip
    save("seal", found)


if __name__ == "__main__":
    {"trips": trips, "overhead": overhead, "loads": loads, "verbosity": verbosity, "seal": seal}[
        sys.argv[1]
    ]()
