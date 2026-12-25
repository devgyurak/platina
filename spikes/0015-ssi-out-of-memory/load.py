"""Spike 0015, question 3: does running the transaction again help against 53200?

Two loads of short SERIALIZABLE transactions, at a fixed arrival rate, on a server with default
settings (max_connections = 100, 64 predicate locks per transaction, default durability):
rooms   reads the 10 rows of a room, checks a sum over them and updates one of them (5,000 rooms)
orders  inserts an order (uuid7 key) and 3 items with a foreign key to it
Each waits 5 to 15 ms between its two statements, for the round trips and the code of a use case.
A third, not run by default, is the load in which spike 0003 met 53200 once (16 workers, back to
back, no second attempt, max_connections = 300):
claims  inserts a uuid7 key, updates an order of its own (almost always), updates the claim
    ... load.py --loads claims --rules once --workers 16 --rate 1000000 --set max_connections=300
The same load meets 53200 without any older transaction when enough workers run it:
    ... load.py --loads claims --rules surface design --workers 95 --processes 5 --rate 1000000 \\
        --holders none
Its latencies mean nothing: at that rate every run is late, by the second a worker may be behind.

Beside it, one other transaction is or is not open and idle:
none             no other transaction
snapshot         SERIALIZABLE, has read one row, has no transaction ID
xid              READ COMMITTED, has a transaction ID (a migration, a batch job)
snapshot burst   the first, open for 2 seconds of every 5
xid burst        the second, open for 2 seconds of every 5
and 53200 is handled by one of three rules (40001 / 40P01 are always tried again):
surface    53200 ends the run, as Platina does today; 4 attempts, waits up to 10, 20, 40 ms
design     53200 is tried again in the same way
patient    5 attempts, waits up to 50, 100, 200, 400 ms
once       one attempt, whatever the error (only for the claims load)
The waits are random between 0 and the limit (full jitter).

Run from the root of the repository (about 25 minutes; it starts its own container):
    uv run python spikes/0015-ssi-out-of-memory/load.py [--reps 3] [--seconds 10] [--rate 1000]
"""

import argparse
import collections
import contextlib
import multiprocessing as mp
import random
import statistics
import threading
import time
import uuid

import psycopg
from common import SERIALIZABLE, connect, rollback, save, start

ROOMS = 5_000
SCHEMA = f"""
DROP TABLE IF EXISTS item, orders, line, claim, own;
CREATE TABLE line (id int PRIMARY KEY, room int NOT NULL, amount int NOT NULL)
    WITH (fillfactor = 70);
INSERT INTO line SELECT row_number() OVER (ORDER BY random()), n % {ROOMS}, 10
    FROM generate_series(1, {ROOMS * 10}) n;
CREATE INDEX line_room ON line (room);
CREATE TABLE orders (id uuid PRIMARY KEY, total int NOT NULL);
CREATE TABLE item (id uuid PRIMARY KEY, order_id uuid NOT NULL REFERENCES orders, n int NOT NULL);
CREATE INDEX item_order ON item (order_id);
INSERT INTO orders SELECT uuidv7(), 30 FROM generate_series(1, 20000);
INSERT INTO item SELECT uuidv7(), id, 1 FROM orders;
CREATE TABLE claim (id uuid PRIMARY KEY, result jsonb);
CREATE TABLE own (id int PRIMARY KEY, total int NOT NULL) WITH (fillfactor = 70);
INSERT INTO own SELECT n, 0 FROM generate_series(1, 100000) n;
"""
RULES = {  # attempts, base of the wait in ms, cap in ms, whether 53200 is tried again
    "surface": (4, 10, 200, False),
    "design": (4, 10, 200, True),
    "patient": (5, 50, 800, True),
    "once": (1, 0, 0, False),
}
HOLDERS = ("none", "snapshot", "xid", "snapshot burst", "xid burst")
WARM_UP = 3.0


def use_case(rng) -> None:
    time.sleep(rng.uniform(0.005, 0.015))


def rooms(conn, rng) -> None:
    room = rng.randrange(ROOMS)
    rows = conn.execute("SELECT id, amount FROM line WHERE room = %s", [room]).fetchall()
    use_case(rng)
    if sum(amount for _, amount in rows) < 10_000_000:
        line = rng.choice(rows)[0]
        conn.execute("UPDATE line SET amount = amount + 1 WHERE id = %s", [line])


def orders(conn, rng) -> None:
    order = uuid.uuid7()
    conn.execute("INSERT INTO orders VALUES (%s, 30)", [order])
    use_case(rng)
    values = [v for n in range(3) for v in (uuid.uuid7(), order, n)]
    conn.execute("INSERT INTO item VALUES (%s,%s,%s), (%s,%s,%s), (%s,%s,%s)", values)


def claims(conn, rng) -> None:
    claim, order = uuid.uuid7(), rng.randrange(1, 100_001)
    conn.execute("INSERT INTO claim (id) VALUES (%s)", [claim])
    conn.execute("SELECT * FROM own WHERE id = %s", [order])
    conn.execute("UPDATE own SET total = total + 1 WHERE id = %s", [order])
    conn.execute("UPDATE claim SET result = '{}' WHERE id = %s", [claim])


LOADS = {"rooms": rooms, "orders": orders, "claims": claims}


def run_once(conn, work, rng, rule, seen) -> str:
    """One run with its attempts: 'ok', or the SQLSTATE that ended it."""
    attempts, base, cap, again = RULES[rule]
    for attempt in range(1, attempts + 1):
        try:
            conn.execute(SERIALIZABLE)
            work(conn, rng)
            conn.execute("COMMIT")
            seen["ok"] += 1
            return "ok"
        except psycopg.Error as error:
            state = error.sqlstate or type(error).__name__
            if state == "53200":
                seen[f"53200 {error.diag.source_function}"] += 1
            seen[state] += 1
            rollback(conn)
        if attempt == attempts or not (state in ("40001", "40P01") or (state == "53200" and again)):
            return state
        time.sleep(rng.random() * min(cap, base * 2 ** (attempt - 1)) / 1000)
    raise AssertionError


def worker(load, rule, every, begin_at, end_at, seed, ended, seen, waits) -> None:
    rng = random.Random(seed)
    with connect() as conn:
        due = begin_at - WARM_UP + rng.random() * every
        while max(due, time.time()) < end_at:
            time.sleep(max(0.0, due - time.time()))
            started = time.time()
            counted = seen if started >= begin_at else collections.Counter()
            result = run_once(conn, LOADS[load], rng, rule, counted)
            if started >= begin_at:
                ended[result] += 1
                waits.append((time.time() - max(due, begin_at), result))
            due = max(due + every, time.time() - 1.0)  # a late worker catches up for a second


def process(load, rule, threads, every, begin_at, end_at, seed, queue) -> None:
    ended, seen, waits = collections.Counter(), collections.Counter(), []
    arguments = (load, rule, every, begin_at, end_at)
    pool = [
        threading.Thread(target=worker, args=(*arguments, seed * 1000 + t, ended, seen, waits))
        for t in range(threads)
    ]
    for t in pool:
        t.start()
    for t in pool:
        t.join()
    queue.put((ended, seen, waits))


def hold(kind: str, end_at: float) -> None:
    """The other transaction. When a timeout of the server ends it, a new one is opened."""
    while kind != "none" and time.time() < end_at:
        try:
            with connect() as conn:
                hold_open(conn, kind, end_at)
        except psycopg.Error:
            pass


def hold_open(conn, kind: str, end_at: float) -> None:
    while time.time() < end_at:
        if kind.startswith("snapshot"):
            conn.execute(f"{SERIALIZABLE}; SELECT 1 FROM orders LIMIT 1")
        else:
            conn.execute("BEGIN; SELECT pg_current_xact_id()")
        until = min(end_at, time.time() + 2.0) if kind.endswith("burst") else end_at
        with contextlib.suppress(StopIteration):  # returns early when the server hangs up
            next(conn.notifies(timeout=max(0.0, until - time.time())))
        rollback(conn)
        if kind.endswith("burst"):
            time.sleep(3.0)


def percentile(values: list[float], p: float) -> float | None:
    return round(1000 * sorted(values)[int(p * (len(values) - 1))], 1) if values else None


def cell(load, kind, rule, options, seed) -> dict:
    with connect() as conn:
        conn.execute(SCHEMA)
        conn.execute("VACUUM ANALYZE")
    begin_at = time.time() + WARM_UP + 1.5
    end_at = begin_at + options.seconds
    queue = mp.Queue()
    threads = options.workers // options.processes
    every = options.workers / options.rate
    procs = [
        mp.Process(
            target=process,
            args=(load, rule, threads, every, begin_at, end_at, seed * 100 + p, queue),
        )
        for p in range(options.processes)
    ]
    for p in procs:
        p.start()
    time.sleep(max(0.0, begin_at - WARM_UP - time.time()))
    # It outlives the last run: a run must not succeed because the measurement is over.
    holding = threading.Thread(target=hold, args=(kind, end_at + 2.0))
    holding.start()
    ended, seen, waits = collections.Counter(), collections.Counter(), []
    for _ in procs:
        e, s, w = queue.get()
        ended += e
        seen += s
        waits += w
    for p in procs:
        p.join()
    holding.join()
    runs = sum(ended.values())
    attempts = sum(v for k, v in seen.items() if " " not in k)
    good = [w for w, r in waits if r == "ok"]
    return {
        "load": load,
        "holder": kind,
        "rule": rule,
        "workers": options.workers,
        "rate": options.rate,
        "runs": runs,
        "succeeded": ended["ok"],
        "success_percent": round(100 * ended["ok"] / runs, 2),
        "ended_53200": ended["53200"],
        "ended_40001": ended["40001"],
        "ended_other": runs - ended["ok"] - ended["53200"] - ended["40001"],
        "attempts_per_run": round(attempts / runs, 3),
        "attempts_53200_percent": round(100 * seen["53200"] / attempts, 2),
        "attempts_40001_percent": round(100 * seen["40001"] / attempts, 2),
        "where": {k[6:]: v for k, v in seen.items() if " " in k},
        "ok_ms_p50": percentile(good, 0.5),
        "ok_ms_p99": percentile(good, 0.99),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--seconds", type=float, default=10)
    parser.add_argument("--rate", type=int, default=1000, help="runs per second, all workers")
    parser.add_argument("--workers", type=int, default=64)
    parser.add_argument("--processes", type=int, default=8)
    parser.add_argument("--loads", nargs="*", default=["rooms", "orders"])
    parser.add_argument("--holders", nargs="*", default=list(HOLDERS))
    parser.add_argument("--rules", nargs="*", default=["surface", "design", "patient"])
    parser.add_argument("--set", nargs="*", default=[], help="server settings, name=value")
    parser.add_argument("--label", default="default")
    options = parser.parse_args()
    start(dict(s.split("=", 1) for s in options.set))
    cells = [(a, h, r) for a in options.loads for h in options.holders for r in options.rules]
    found = collections.defaultdict(list)
    for rep in range(options.reps):
        for i, key in enumerate(cells):
            record = cell(*key, options, seed=100 * rep + i)
            record |= {"label": options.label, "rep": rep}
            found[key].append(record)
            save("load.jsonl", [record])
            print(record, flush=True)
    columns = (
        "success_percent",
        "attempts_per_run",
        "attempts_53200_percent",
        "attempts_40001_percent",
        "ok_ms_p50",
        "ok_ms_p99",
    )
    print("\n| load | holder | rule | runs/s | " + " | ".join(columns) + " |")
    for key, records in found.items():
        cells_ = [f"{statistics.median(r['runs'] for r in records) / options.seconds:.0f}"]
        for c in columns:
            values = sorted(r[c] for r in records if r[c] is not None) or [None]
            cells_.append(f"{values[len(values) // 2]} ({values[0]}-{values[-1]})")
        print("| " + " | ".join([*key, *cells_]) + " |")


if __name__ == "__main__":
    main()
