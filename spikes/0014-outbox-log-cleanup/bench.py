"""Spike 0014: key and cleanup of the outbox log (throwaway; see the write-up)."""

import datetime as dt
import json
import statistics
import sys
import threading
import time
from pathlib import Path

import psycopg

RESULTS = Path(__file__).resolve().parent / "results"
SERVER = "host=localhost port=26433 user=platina password=platina dbname="
DSN = SERVER + "spike0014"
DAY = dt.timedelta(days=1)
NOW = dt.datetime.now(dt.UTC)
START = NOW - 4 * DAY  # four days of rows, two of them old
LAYOUTS = ("key", "id", "parts")
PAYLOAD = json.dumps(
    {
        "order_id": "0198c0de-0000-7000-8000-000000000001",
        "user_id": "0198c0de-0000-7000-8000-000000000002",
        "total": {"amount": "129.90", "currency": "EUR"},
        "paid_at": "2026-12-25T10:00:00.000000+00:00",
        "method": "card",
    }
)
COLUMNS = """xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
    seq bigint GENERATED ALWAYS AS IDENTITY, at timestamptz NOT NULL DEFAULT now(),
    type text NOT NULL, aggregate_id text NOT NULL, aggregate_version bigint NOT NULL,
    payload jsonb NOT NULL"""
KEYS = {"key": "(xid, seq)", "id": "(seq)", "parts": "(xid, seq, at)"}
READ = """SELECT xid, seq, payload FROM log WHERE (xid, seq) > (%s::text::xid8, %s)
    AND xid < pg_snapshot_xmin(pg_current_snapshot()) ORDER BY xid, seq LIMIT 1000"""


def connect(**kwargs):
    return psycopg.connect(DSN, autocommit=True, prepare_threshold=None, **kwargs)


def create(conn, layout: str) -> None:
    conn.execute("DROP TABLE IF EXISTS log")
    parts = " PARTITION BY RANGE (at)" if layout == "parts" else ""
    conn.execute(f"CREATE TABLE log ({COLUMNS}, PRIMARY KEY {KEYS[layout]}){parts}")
    if layout == "id":
        conn.execute("CREATE INDEX log_order ON log (xid, seq)")
    if layout == "parts":
        for day in range(6):
            low, high = START + day * DAY, START + (day + 1) * DAY
            conn.execute(
                f"CREATE TABLE log_{day} PARTITION OF log FOR VALUES FROM ('{low}') TO ('{high}')"
            )


def fill(conn, rows: int) -> None:
    """Rows of the four days; their xids are old (700 different ones) and in the order of time."""
    conn.execute(
        """INSERT INTO log (xid, at, type, aggregate_id, aggregate_version, payload)
        SELECT (3 + n * 700 / %(rows)s)::text::xid8, %(start)s + n * %(step)s, 'shop.OrderPaid',
               gen_random_uuid()::text, 1, %(payload)s::jsonb
        FROM generate_series(0, %(rows)s::bigint - 1) n""",
        {"rows": rows, "start": START, "step": 4 * DAY / rows, "payload": PAYLOAD},
    )
    conn.execute("VACUUM (ANALYZE) log")
    conn.execute("CHECKPOINT")


def write(conn) -> None:
    conn.execute(
        "INSERT INTO log (type, aggregate_id, aggregate_version, payload) "
        "VALUES ('shop.OrderPaid', gen_random_uuid()::text, 1, %s::jsonb)",
        (PAYLOAD,),
    )


BATCH = 10_000
RESTART = f"""DELETE FROM log WHERE ctid = ANY (ARRAY(SELECT ctid FROM log ORDER BY xid, seq
    LIMIT {BATCH})) AND at < %s"""
"""Each batch from the start of the index: the first idea, kept for the comparison of O6."""
AFTER = f"""WITH batch AS MATERIALIZED (SELECT ctid, xid, seq, at < %s AS expired FROM log
        WHERE (xid, seq) > (%s::text::xid8, %s::bigint) ORDER BY xid, seq LIMIT {BATCH}),
    gone AS (DELETE FROM log WHERE ctid = ANY (ARRAY(SELECT ctid FROM batch WHERE expired))
        RETURNING 1),
    last AS (SELECT xid, seq FROM batch ORDER BY xid DESC, seq DESC LIMIT 1)
    SELECT (SELECT count(*) FROM batch WHERE expired), (SELECT count(*) FROM gone),
        last.xid::text, last.seq FROM last"""
"""What the verdict recommends and #23 runs: each batch after the last key of the one before."""

LAST = f"""SELECT batch.xid::text, batch.seq FROM (SELECT xid, seq FROM log
        WHERE (xid, seq) > (%s::text::xid8, %s::bigint) ORDER BY xid, seq LIMIT {BATCH}) batch
    ORDER BY batch.xid DESC, batch.seq DESC LIMIT 1"""
"""The key at which that batch ends."""


def expire(conn, layout: str, limit: dt.datetime) -> int:
    if layout == "parts":
        conn.execute("DROP TABLE log_0")
        conn.execute("DROP TABLE log_1")
        return 2
    batches, after = 0, ("0", 0)
    while True:
        row = conn.execute(AFTER, (limit, *after)).fetchone()
        batches += 1
        if row is None or not row[0]:
            return batches
        after = row[2:]


def expire_restarting(conn, limit: dt.datetime) -> int:
    batches = 0
    while True:
        batches += 1
        if conn.execute(RESTART, (limit,)).rowcount < BATCH:
            return batches


def explained(conn, statement: str, params: tuple) -> dict:
    """What the statement itself did, whatever else the server was doing."""
    ((found,),) = conn.execute(
        "EXPLAIN (ANALYZE, WAL, BUFFERS, FORMAT JSON) " + statement, params
    ).fetchall()
    plan = found[0]["Plan"]
    return {
        "bytes": plan["WAL Bytes"], "images": plan["WAL FPI"],
        "buffers": plan["Shared Hit Blocks"] + plan["Shared Read Blocks"],
    }  # fmt: skip


def lsn(conn) -> int:
    found = conn.execute("SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(), '0/0')").fetchone()
    return int(found[0])


# ------------------------------------------------------------------ 1. WAL


def wal() -> list[dict]:
    """Of the statements' own records: neither the commit's nor another session's."""
    out = []
    count = 10_000
    insert = (
        "INSERT INTO log (type, aggregate_id, aggregate_version, payload) "
        "VALUES ('shop.OrderPaid', gen_random_uuid()::text, 1, %s::jsonb)"
    )
    with connect() as conn:
        for layout in LAYOUTS:
            create(conn, layout)
            fill(conn, 500_000)
            taken = [explained(conn, insert, (PAYLOAD,)) for _ in range(count)]
            plain = [one["bytes"] for one in taken if not one["images"]]
            row = {"layout": layout, "insert_bytes": round(statistics.mean(plain)),
                   "with_images": count - len(plain)}  # fmt: skip
            if layout != "parts":
                conn.execute("CHECKPOINT")
                after, deleted = ("0", 0), []
                before = conn.execute("SELECT count(*) FROM log").fetchone()[0]
                for _ in range(10):
                    # EXPLAIN does not return the last key, so it is read before the rows go. The
                    # columns are qualified: a bare `xid` would sort by the text of the output.
                    last = conn.execute(LAST, after).fetchone()
                    deleted.append(explained(conn, AFTER, (START + 2 * DAY, *after)))
                    after = last
                gone = before - conn.execute("SELECT count(*) FROM log").fetchone()[0]
                assert gone == 10 * BATCH, gone
                row["delete_bytes_after_a_checkpoint"] = round(
                    sum(one["bytes"] for one in deleted) / gone
                )
                row["delete_images"] = sum(one["images"] for one in deleted)
            out.append(row)
            print(row, flush=True)
    return out


# ------------------------------------------------------------------ 2. the reader's plan


def plan() -> list[dict]:
    out = []
    for layout in LAYOUTS:
        with connect() as conn:
            create(conn, layout)
            fill(conn, 2_000_000)
            for stage in ("full", "deleted", "vacuumed"):
                if stage == "deleted":
                    expire(conn, layout, START + 2 * DAY)
                if stage == "vacuumed":
                    conn.execute("VACUUM log")
                for position in ("0", "700"):
                    lines = conn.execute(
                        "EXPLAIN (ANALYZE, BUFFERS) " + READ, (position, 0)
                    ).fetchall()
                    out.append(
                        {
                            "layout": layout, "stage": stage, "from": position,
                            "plan": [line for (line,) in lines],
                        }
                    )  # fmt: skip
                    print(layout, stage, position, *out[-1]["plan"], sep="\n  ", flush=True)
    return out


# ------------------------------------------------------------------ 3. cleanup under load


class Load:
    """Writers on a fixed schedule, so that a stall shows in the latencies of what it delays, and
    one reader that follows them."""

    def __init__(self, workers: int = 8, rate: float = 400) -> None:
        self.writes: list[tuple[float, float]] = []
        self.reads: list[tuple[float, float]] = []
        self.errors: list[str] = []
        self.read_rows = 0
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._write, args=(n, workers, rate)) for n in range(workers)
        ] + [threading.Thread(target=self._read)]

    def _write(self, n: int, workers: int, rate: float) -> None:
        with connect() as conn:
            due = time.perf_counter() + n / rate
            while not self._stop.is_set():
                time.sleep(max(0.0, due - time.perf_counter()))
                try:
                    with conn.transaction():
                        conn.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
                        write(conn)
                except psycopg.Error as error:
                    self.errors.append(f"{error.sqlstate} {error}")
                self.writes.append((due, (time.perf_counter() - due) * 1000))
                due += workers / rate

    def _read(self) -> None:
        position = ("703", 0)
        with connect() as conn:
            while not self._stop.is_set():
                began = time.perf_counter()
                rows = conn.execute(READ, position).fetchall()
                self.reads.append((began, (time.perf_counter() - began) * 1000))
                self.read_rows += len(rows)
                if rows:
                    position = (str(rows[-1][0]), rows[-1][1])
                time.sleep(0.05)

    def __enter__(self):
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, *_):
        time.sleep(0.5)
        self._stop.set()
        for thread in self._threads:
            thread.join()

    def between(self, start: float, end: float) -> dict:
        return {
            "writes": spread([ms for due, ms in self.writes if start <= due < end]),
            "reads": spread([ms for due, ms in self.reads if start <= due < end]),
        }


def spread(taken: list[float]) -> dict:
    taken = sorted(taken)
    if len(taken) < 2:
        return {"n": len(taken), "max": round(max(taken, default=0), 1)}
    return {
        "n": len(taken),
        "p50": round(statistics.median(taken), 1),
        "p99": round(taken[int(len(taken) * 0.99)], 1),
        "max": round(taken[-1], 1),
    }


def cleanup() -> list[dict]:
    out = []
    for turn in range(3):
        for layout in LAYOUTS:
            with connect() as conn:
                create(conn, layout)
                fill(conn, 4_000_000)
                with Load() as load:
                    time.sleep(2)
                    quiet = time.perf_counter()
                    time.sleep(20)
                    began, before = time.perf_counter(), lsn(conn)
                    batches = expire(conn, layout, START + 2 * DAY)
                    ended, after = time.perf_counter(), lsn(conn)
                    if layout != "parts":
                        conn.execute("VACUUM log")
                    vacuumed, last = time.perf_counter(), lsn(conn)
                    time.sleep(1)
                row = {
                    "round": turn, "layout": layout, "batches": batches,
                    "seconds": round(ended - began, 2),
                    "vacuum_seconds": round(vacuumed - ended, 2),
                    "wal_mb": round((after - before) / 1e6, 1),
                    "vacuum_wal_mb": round((last - after) / 1e6, 1),
                    "quiet": load.between(quiet, began), "during": load.between(began, ended),
                    "vacuum": load.between(ended, vacuumed),
                    "written": len(load.writes), "read": load.read_rows, "errors": load.errors[:3],
                }  # fmt: skip
                out.append(row)
                print(row, flush=True)
    return out


# ------------------------------------------------------------------ 4. beside an open run


def beside_open() -> list[dict]:
    out = []
    for turn in range(3):
        for layout in LAYOUTS:
            with connect() as conn, connect() as slow:
                create(conn, layout)
                fill(conn, 400_000)
                with Load() as load:
                    time.sleep(2)
                    slow.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
                    write(slow)
                    closing = threading.Timer(5, lambda conn=slow: conn.execute("COMMIT"))
                    began = time.perf_counter()
                    closing.start()
                    expire(conn, layout, START + 2 * DAY)
                    ended = time.perf_counter()
                    closing.join()
                    time.sleep(1)
                row = {
                    "round": turn, "layout": layout, "cleanup_seconds": round(ended - began, 2),
                    "during": load.between(began, ended + 0.5), "errors": load.errors[:3],
                }  # fmt: skip
                out.append(row)
                print(row, flush=True)
    return out


MAINTENANCE = {
    "drop": ["DROP TABLE log_0"],
    "detach": ["ALTER TABLE log DETACH PARTITION log_0 CONCURRENTLY", "DROP TABLE log_0"],
    "truncate": ["TRUNCATE log_0"],
}


def locks() -> list[dict]:
    """What each way to empty a partition does to the inserts while a run is open for 3 s."""
    out = []
    for turn in range(3):
        for name, statements in MAINTENANCE.items():
            with connect() as conn, connect() as slow:
                create(conn, "parts")
                fill(conn, 40_000)
                with Load() as load:
                    time.sleep(1)
                    slow.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
                    write(slow)
                    closing = threading.Timer(3, lambda conn=slow: conn.execute("COMMIT"))
                    began = time.perf_counter()
                    closing.start()
                    for statement in statements:
                        conn.execute(statement)
                    ended = time.perf_counter()
                    closing.join()
                    time.sleep(1)
                row = {"round": turn, "how": name, "seconds": round(ended - began, 2),
                       "during": load.between(began, began + 3.5)}  # fmt: skip
                out.append(row)
                print(row, flush=True)
    return out


def refusals() -> list[dict]:
    """Two things a partitioned log cannot do."""
    out = []
    with connect() as conn:
        create(conn, "parts")
        for name, statement in {
            "an event of a day without a partition":
                "INSERT INTO log (at, type, aggregate_id, aggregate_version, payload) "
                "VALUES (now() + interval '9 days', 't', 'a', 1, '{}')",
            "detach concurrently beside a default partition":
                "ALTER TABLE log DETACH PARTITION log_0 CONCURRENTLY",
        }.items():  # fmt: skip
            if name.startswith("detach"):
                conn.execute("CREATE TABLE log_default PARTITION OF log DEFAULT")
            try:
                conn.execute(statement)
            except psycopg.Error as error:
                out.append({"what": name, "sqlstate": error.sqlstate, "message": str(error)})
            else:
                out.append({"what": name, "sqlstate": None})
            print(out[-1], flush=True)
    return out


# ------------------------------------------------------------------ 5. beside an old snapshot


def snapshot() -> list[dict]:
    """1,000,000 of 2,000,000 rows, without other load, with and without an older snapshot."""
    out = []
    for restart in (True, False):
        for held in (False, True):
            with connect() as conn, connect() as idle:
                create(conn, "key")
                fill(conn, 2_000_000)
                if held:
                    idle.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
                    idle.execute("SELECT 1 FROM pg_class LIMIT 1")
                began = time.perf_counter()
                limit = START + 2 * DAY
                batches = expire_restarting(conn, limit) if restart else expire(conn, "key", limit)
                seconds = time.perf_counter() - began
                left = conn.execute("SELECT count(*) FROM log WHERE at < %s", (limit,)).fetchone()
                statement = (RESTART, (limit,)) if restart else (AFTER, (limit, "350", 0))
                row = {"restart": restart, "older_snapshot": held, "batches": batches,
                       "seconds": round(seconds, 1), "old_rows_left": left[0],
                       "buffers_of_one_more_batch": explained(conn, *statement)["buffers"]}  # fmt: skip
                out.append(row)
                print(row, flush=True)
    return out


def young_rows() -> list[dict]:
    """Where a cleanup ends when rows that are not old come first in the order of the key."""
    out = []
    for count in (1, BATCH - 1, BATCH):
        with connect() as conn:
            create(conn, "key")
            fill(conn, 100_000)
            conn.execute(
                """INSERT INTO log (xid, at, type, aggregate_id, aggregate_version, payload)
                SELECT '1'::xid8, now(), 't', 'a', 1, '{}' FROM generate_series(1, %s)""",
                (count,),
            )
            expire(conn, "key", START + 2 * DAY)
            left = conn.execute(
                "SELECT count(*) FROM log WHERE at < %s", (START + 2 * DAY,)
            ).fetchone()
            out.append({"young_rows_in_front": count, "old_rows_left": left[0]})
            print(out[-1], flush=True)
    return out


# ------------------------------------------------------------------ 6. steady state


def steady() -> list[dict]:
    out = []
    for layout in ("key", "id"):
        with connect() as conn:
            create(conn, layout)
            sizes = []
            for cycle in range(22):
                day = START + cycle * DAY
                conn.execute(
                    """INSERT INTO log (at, type, aggregate_id, aggregate_version, payload)
                    SELECT %s, 'shop.OrderPaid', gen_random_uuid()::text, 1, %s::jsonb
                    FROM generate_series(1, 200000)""",
                    (day, PAYLOAD),
                )
                if cycle >= 2:
                    expire(conn, layout, day - 1.5 * DAY)
                    conn.execute("VACUUM log")
                    sizes.append(
                        conn.execute(
                            "SELECT pg_table_size('log') / 1000000, pg_indexes_size('log') / 1000000"
                        ).fetchone()
                    )
            out.append({"layout": layout, "table_and_index_mb": sizes})
            print(out[-1], flush=True)
    return out


PARTS = {
    "wal": wal, "plan": plan, "cleanup": cleanup, "open": beside_open, "locks": locks,
    "refusals": refusals, "snapshot": snapshot, "young": young_rows, "steady": steady,
}  # fmt: skip

if __name__ == "__main__":
    with psycopg.connect(SERVER + "platina", autocommit=True) as server:
        if not server.execute("SELECT 1 FROM pg_database WHERE datname = 'spike0014'").fetchone():
            server.execute("CREATE DATABASE spike0014")
    RESULTS.mkdir(exist_ok=True)
    for name in sys.argv[1:]:
        found = {"part": name, "at": dt.datetime.now(dt.UTC).isoformat(), "rows": PARTS[name]()}
        (RESULTS / f"{name}.json").write_text(json.dumps(found, indent=1))
