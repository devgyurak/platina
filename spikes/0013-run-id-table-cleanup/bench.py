"""Spike 0013: the cleanup cost of the run-ID tables (throwaway; see the write-up)."""

import datetime as dt
import hashlib
import itertools
import json
import statistics
import sys
import threading
import time
import uuid
from pathlib import Path

import psycopg

RESULTS = Path(__file__).resolve().parent / "results"
SERVER = "host=localhost port=26433 user=platina password=platina dbname="
DSN = SERVER + "spike0013"
DAY = 86_400_000
NOW = int(time.time() * 1000)
START = NOW - 4 * DAY  # four days of rows, two of them expired
LAYOUTS = ("plain", "btree", "brin", "parts", "parts-nodefault")


def connect(**kwargs):
    return psycopg.connect(DSN, autocommit=True, prepare_threshold=None, **kwargs)


def uuid7_at(ms: int, n: int) -> str:
    """A uuid7 with the time ``ms``; the rest is a hash of ``n``."""
    rest = int.from_bytes(hashlib.blake2b(str(n).encode(), digest_size=10).digest())
    value = (ms << 80) | rest
    value = value & ~(0xF << 76) | (7 << 76)
    value = value & ~(0x3 << 62) | (0x2 << 62)
    return str(uuid.UUID(int=value))


def bound(ms: int) -> str:
    return str(uuid.UUID(int=ms << 80))


def create(conn, layout: str) -> None:
    conn.execute("DROP TABLE IF EXISTS claim")
    if layout.startswith("parts"):
        conn.execute('CREATE TABLE claim (id text COLLATE "C" PRIMARY KEY) PARTITION BY RANGE (id)')
        for day in range(6):
            low, high = bound(START + day * DAY), bound(START + (day + 1) * DAY)
            conn.execute(
                f"CREATE TABLE claim_{day} PARTITION OF claim FOR VALUES FROM ('{low}') TO ('{high}')"
            )
        if layout == "parts":
            conn.execute("CREATE TABLE claim_default PARTITION OF claim DEFAULT")
        return
    extra = "" if layout == "plain" else ", claimed_at timestamptz NOT NULL DEFAULT now()"
    conn.execute(f'CREATE TABLE claim (id text COLLATE "C" PRIMARY KEY{extra})')
    if layout in ("btree", "brin"):
        conn.execute(f"CREATE INDEX claim_at ON claim USING {layout} (claimed_at)")


def fill(conn, layout: str, rows: int) -> None:
    timed = layout in ("btree", "brin")
    columns = "(id, claimed_at)" if timed else "(id)"
    step = 4 * DAY / rows
    with conn.cursor() as cur, cur.copy(f"COPY claim {columns} FROM STDIN") as copy:
        for n in range(rows):
            ms = int(START + n * step)
            at = (dt.datetime.fromtimestamp(ms / 1000, dt.UTC),) if timed else ()
            copy.write_row((uuid7_at(ms, n), *at))
    conn.execute("VACUUM (ANALYZE) claim")
    conn.execute("CHECKPOINT")


def lsn(conn) -> int:
    found = conn.execute("SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(), '0/0')").fetchone()
    return int(found[0])


def fpi(conn) -> int:
    conn.execute("SELECT pg_stat_force_next_flush()")
    return conn.execute("SELECT wal_fpi FROM pg_stat_wal").fetchone()[0]


def claim(conn, key: str) -> None:
    conn.execute("INSERT INTO claim (id) VALUES (%s)", (key,))


# ------------------------------------------------------------------ 1. WAL


def wal() -> list[dict]:
    try:
        return measure_wal()
    finally:
        with connect() as conn:
            conn.execute("ALTER SYSTEM RESET full_page_writes")
            conn.execute("SELECT pg_reload_conf()")


def measure_wal() -> list[dict]:
    out = []
    count = 20_000
    with connect() as conn:
        for layout in LAYOUTS:
            for keys in ("uuid7", "caller"):
                if keys == "caller" and layout == "parts-nodefault":
                    continue
                create(conn, layout)
                fill(conn, layout, 500_000)
                made = [
                    str(uuid.uuid7()) if keys == "uuid7" else f"key:{uuid.uuid4()}"
                    for _ in range(count)
                ]
                for images in (True, False):
                    conn.execute(f"ALTER SYSTEM SET full_page_writes = {'on' if images else 'off'}")
                    conn.execute("SELECT pg_reload_conf()")
                    time.sleep(0.5)
                    conn.execute("CHECKPOINT")
                    half = made[: count // 2] if images else made[count // 2 :]
                    before, pages = lsn(conn), fpi(conn)
                    for key in half:
                        with conn.transaction():
                            claim(conn, key)
                    out.append(
                        {
                            "layout": layout, "keys": keys, "full_page_images": images,
                            "bytes": round((lsn(conn) - before) / len(half)),
                            "images": fpi(conn) - pages,
                        }
                    )  # fmt: skip
        for size in (32, 1024):
            conn.execute("DROP TABLE IF EXISTS result")
            conn.execute(
                'CREATE TABLE result (id text COLLATE "C" PRIMARY KEY, fingerprint bytea NOT NULL, '
                "body jsonb NOT NULL, stored_at timestamptz NOT NULL DEFAULT now())"
            )
            body = json.dumps({"xid": "123456", "events": []})
            conn.execute("CHECKPOINT")
            before = lsn(conn)
            for n in range(5_000):
                print_of = hashlib.shake_256(str(n).encode()).digest(size)
                conn.execute(
                    "INSERT INTO result (id, fingerprint, body) VALUES (%s, %s, %s)",
                    (f"key:{uuid.uuid4()}", print_of, body),
                )
            out.append(
                {"result_row_fingerprint": size, "bytes": round((lsn(conn) - before) / 5_000)}
            )
    return out


# ------------------------------------------------------------------ 2. cleanup under load


class Writers:
    """Claims on a fixed schedule; a latency counts from when the claim was due."""

    def __init__(self, workers: int = 8, rate: float = 400) -> None:
        self.latencies: list[tuple[float, float]] = []
        self.errors: list[str] = []
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._run, args=(n, workers, rate)) for n in range(workers)
        ]

    def _run(self, n: int, workers: int, rate: float) -> None:
        with connect() as conn:
            due = time.perf_counter() + n / rate
            while not self._stop.is_set():
                time.sleep(max(0.0, due - time.perf_counter()))
                try:
                    with conn.transaction():
                        conn.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
                        claim(conn, str(uuid.uuid7()))
                except psycopg.Error as error:
                    self.errors.append(f"{error.sqlstate} {error}")
                self.latencies.append((due, (time.perf_counter() - due) * 1000))
                due += workers / rate

    def __enter__(self):
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        for thread in self._threads:
            thread.join()

    def between(self, start: float, end: float) -> dict:
        taken = sorted(ms for due, ms in self.latencies if start <= due < end)
        if len(taken) < 2:
            return {"claims": len(taken), "max": round(max(taken, default=0), 1)}
        return {
            "claims": len(taken),
            "p50": round(statistics.median(taken), 1),
            "p99": round(taken[int(len(taken) * 0.99)], 1),
            "max": round(taken[-1], 1),
        }


def expire(conn, layout: str, batch: int = 10_000) -> int:
    """Remove the first two days; the number of batches."""
    if layout == "parts":
        conn.execute("DROP TABLE claim_0")
        conn.execute("DROP TABLE claim_1")
        return 2
    if layout == "parts-nodefault":
        for day in (0, 1):
            conn.execute(f"ALTER TABLE claim DETACH PARTITION claim_{day} CONCURRENTLY")
            conn.execute(f"DROP TABLE claim_{day}")
        return 2
    limit = START + 2 * DAY
    if layout == "plain":
        where, value, order = "id < %s", bound(limit), "id"
    else:
        where, order = "claimed_at < %s", "claimed_at"
        value = dt.datetime.fromtimestamp(limit / 1000, dt.UTC)
        if layout == "brin":
            order = ""
    ordered = f"ORDER BY {order} " if order else ""
    batches = 0
    while True:
        gone = conn.execute(
            f"DELETE FROM claim WHERE ctid = ANY (ARRAY(SELECT ctid FROM claim WHERE {where} "
            f"{ordered}LIMIT {batch}))",
            (value,),
        ).rowcount
        batches += 1
        if gone < batch:
            return batches


def cleanup() -> list[dict]:
    out = []
    for turn in range(3):
        for layout in LAYOUTS:
            with connect() as conn:
                create(conn, layout)
                fill(conn, layout, 4_000_000)
                with Writers() as writers:
                    time.sleep(2)
                    quiet = time.perf_counter()
                    time.sleep(20)
                    began, before = time.perf_counter(), lsn(conn)
                    batches = expire(conn, layout)
                    ended, after = time.perf_counter(), lsn(conn)
                    if not layout.startswith("parts"):
                        conn.execute("VACUUM claim")
                    vacuumed, last = time.perf_counter(), lsn(conn)
                    time.sleep(1)
                row = {
                    "round": turn, "layout": layout, "batches": batches,
                    "seconds": round(ended - began, 2),
                    "vacuum_seconds": round(vacuumed - ended, 2),
                    "wal_mb": round((after - before) / 1e6, 1),
                    "vacuum_wal_mb": round((last - after) / 1e6, 1),
                    "quiet": writers.between(quiet, began),
                    "during": writers.between(began, ended),
                    "vacuum": writers.between(ended, vacuumed),
                    "errors": writers.errors[:3],
                }  # fmt: skip
                out.append(row)
                print(row, flush=True)
    return out


# ------------------------------------------------------------------ 6. caller keys and results


def expire_results(conn, batch: int = 10_000) -> int:
    """Expired results and their claims, both in one transaction per batch."""
    batches = 0
    while True:
        with conn.transaction():
            gone = conn.execute(
                "WITH gone AS (DELETE FROM result WHERE ctid = ANY (ARRAY(SELECT ctid FROM result "
                f"WHERE stored_at < %s ORDER BY stored_at LIMIT {batch})) RETURNING id) "
                "DELETE FROM claim USING gone WHERE claim.id = gone.id",
                (dt.datetime.fromtimestamp((START + 2 * DAY) / 1000, dt.UTC),),
            ).rowcount
        batches += 1
        if gone < batch:
            return batches


def results() -> list[dict]:
    """400,000 caller keys of four days, half of them expired, among 2,000,000 other claims."""
    out = []
    rows, body = 400_000, json.dumps({"xid": "123456", "events": []})
    for turn in range(3):
        with connect() as conn:
            create(conn, "plain")
            fill(conn, "plain", 2_000_000)
            conn.execute("DROP TABLE IF EXISTS result")
            conn.execute(
                'CREATE TABLE result (id text COLLATE "C" PRIMARY KEY, fingerprint bytea NOT NULL, '
                "body jsonb NOT NULL, stored_at timestamptz NOT NULL DEFAULT now())"
            )
            conn.execute("CREATE INDEX ON result (stored_at)")
            keys = [f"key:{uuid.uuid4()}" for _ in range(rows)]
            with conn.cursor() as cur, cur.copy("COPY claim (id) FROM STDIN") as copy:
                for key in keys:
                    copy.write_row((key,))
            with conn.cursor() as cur, cur.copy("COPY result FROM STDIN") as copy:
                for n, key in enumerate(keys):
                    at = dt.datetime.fromtimestamp((START + n * 4 * DAY / rows) / 1000, dt.UTC)
                    copy.write_row((key, hashlib.sha256(key.encode()).digest(), body, at))
            conn.execute("VACUUM (ANALYZE) claim")
            conn.execute("VACUUM (ANALYZE) result")
            conn.execute("CHECKPOINT")
            with Writers() as writers:
                time.sleep(2)
                quiet = time.perf_counter()
                time.sleep(20)
                began, before = time.perf_counter(), lsn(conn)
                batches = expire_results(conn)
                ended, after = time.perf_counter(), lsn(conn)
                conn.execute("VACUUM claim")
                conn.execute("VACUUM result")
                vacuumed, last = time.perf_counter(), lsn(conn)
                time.sleep(1)
            left = conn.execute(
                "SELECT (SELECT count(*) FROM result), "
                "(SELECT count(*) FROM claim WHERE id >= 'key:' AND id < 'key;')"
            ).fetchone()
            row = {
                "round": turn, "batches": batches, "left": left,
                "seconds": round(ended - began, 2), "vacuum_seconds": round(vacuumed - ended, 2),
                "wal_bytes_per_key": round((after - before) / (rows - left[0])),
                "vacuum_wal_mb": round((last - after) / 1e6, 1),
                "quiet": writers.between(quiet, began), "during": writers.between(began, ended),
                "vacuum": writers.between(ended, vacuumed), "errors": writers.errors[:3],
            }  # fmt: skip
            out.append(row)
            print(row, flush=True)
    return out


# ------------------------------------------------------------------ 7. beside an old snapshot


def held() -> list[dict]:
    """1,000,000 of 2,000,000 claims go while a transaction keeps an old snapshot: by a batch that
    starts at the beginning each time, and by one that goes on after the last deleted ID."""
    out = []
    for turn, snapshot, bounded in itertools.product(range(3), (False, True), (False, True)):
        with connect() as conn, connect() as old:
            create(conn, "plain")
            fill(conn, "plain", 2_000_000)
            if snapshot:
                old.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
                old.execute("SELECT 1 FROM claim LIMIT 1")
            limit, last, times = bound(START + 2 * DAY), "", []
            began = time.perf_counter()
            while True:
                at = time.perf_counter()
                gone = conn.execute(
                    "WITH gone AS (DELETE FROM claim WHERE ctid = ANY (ARRAY(SELECT ctid FROM claim "
                    "WHERE id > %s AND id < %s ORDER BY id LIMIT 10000)) RETURNING id) "
                    "SELECT count(*), max(id) FROM gone",
                    (last if bounded else "", limit),
                ).fetchone()
                times.append(1000 * (time.perf_counter() - at))
                if gone[0] < 10_000:
                    break
                last = gone[1]
            row = {
                "round": turn, "old_snapshot": snapshot, "bounded": bounded,
                "seconds": round(time.perf_counter() - began, 2),
                "first_batches_ms": round(statistics.median(times[:10]), 1),
                "last_batches_ms": round(statistics.median(times[-11:-1]), 1),
            }  # fmt: skip
            out.append(row)
            print(row, flush=True)
    return out


# ------------------------------------------------------------------ 3. beside an open run


def beside_open() -> list[dict]:
    out = []
    for turn, layout in itertools.product(range(3), LAYOUTS):
        with connect() as conn, connect() as slow:
            create(conn, layout)
            fill(conn, layout, 400_000)
            with Writers() as writers:
                time.sleep(2)
                slow.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
                claim(slow, str(uuid.uuid7()))
                closing = threading.Timer(5, lambda: slow.execute("COMMIT"))
                began = time.perf_counter()
                closing.start()
                expire(conn, layout)
                ended = time.perf_counter()
                closing.join()
                time.sleep(1)
            row = {
                "round": turn, "layout": layout, "cleanup_seconds": round(ended - began, 2),
                "claims": writers.between(began, ended + 0.5), "errors": writers.errors[:3],
            }  # fmt: skip
            out.append(row)
            print(row, flush=True)
    return out


# ------------------------------------------------------------------ 4. the claim rules


def attempt(conn, key: str) -> str:
    try:
        claim(conn, key)
    except psycopg.Error as error:
        return f"{error.sqlstate} {error.diag.message_primary}"
    return "claimed"


def wait_for(conn, key: str, got: list[str]) -> None:
    got.append(attempt(conn, key))


def rules() -> list[dict]:
    out = []
    for layout in LAYOUTS:
        with connect() as one, connect() as two:
            create(one, layout)
            fill(one, layout, 100_000)
            key = str(uuid.uuid7())
            one.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
            claim(one, key)
            locks = one.execute(
                "SELECT relation::regclass::text, locktype FROM pg_locks "
                "WHERE mode = 'SIReadLock' AND pid = pg_backend_pid()"
            ).fetchall()
            two.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
            got: list[str] = []
            waiter = threading.Thread(target=wait_for, args=(two, key, got))
            waiter.start()
            time.sleep(0.5)
            waited = waiter.is_alive()
            one.execute("COMMIT")
            waiter.join()
            two.execute("ROLLBACK")
            row = {
                "layout": layout, "siread_locks": locks, "second_waited": waited,
                "second_got": got, "reused": attempt(one, key),
                "caller_key": attempt(one, "key:order-17"),
                "job_of_last_week": attempt(one, uuid7_at(START - 3 * DAY, 1)),
                "next_week": attempt(one, uuid7_at(NOW + 7 * DAY, 1)),
            }  # fmt: skip
            out.append(row)
            print(row, flush=True)
        if layout == "parts":
            with connect() as conn:
                try:
                    conn.execute("ALTER TABLE claim DETACH PARTITION claim_0 CONCURRENTLY")
                    said = "detached"
                except psycopg.Error as error:
                    said = f"{error.sqlstate} {error.diag.message_primary}"
                out.append({"layout": layout, "detach_concurrently": said})
                print(out[-1], flush=True)
    return out


# ------------------------------------------------------------------ 5. the steady state


def steady() -> list[dict]:
    out = []
    size, kept = 200_000, 400_000
    for layout in ("plain", "btree", "brin"):
        with connect() as conn:
            create(conn, layout)
            sizes, made = [], []
            for _ in range(20 + kept // size):
                keys = [str(uuid.uuid7()) for _ in range(size)]
                with conn.cursor() as cur, cur.copy("COPY claim (id) FROM STDIN") as copy:
                    for key in keys:
                        copy.write_row((key,))
                made.append(keys)
                if len(made) * size > kept:
                    old = made.pop(0)
                    conn.execute("DELETE FROM claim WHERE id <= %s", (old[-1],))
                    conn.execute("VACUUM claim")
                sizes.append(
                    conn.execute(
                        "SELECT pg_table_size('claim') / 1000000, pg_indexes_size('claim') / 1000000"
                    ).fetchone()
                )
            out.append({"layout": layout, "table_and_index_mb": sizes})
            print(out[-1], flush=True)
    return out


def main() -> None:
    parts = {
        "wal": wal, "cleanup": cleanup, "open": beside_open, "rules": rules, "steady": steady,
        "results": results, "held": held,
    }  # fmt: skip
    with psycopg.connect(SERVER + "platina", autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = 'spike0013'").fetchone():
            conn.execute("CREATE DATABASE spike0013")
        version = conn.execute("SELECT version()").fetchone()[0]
    RESULTS.mkdir(exist_ok=True)
    for name in sys.argv[1:] or parts:
        found = parts[name]()
        text = json.dumps({"version": version, "rows": found}, indent=1, default=str)
        (RESULTS / f"{name}.json").write_text(text)
        print(name, "done", flush=True)


if __name__ == "__main__":
    main()
