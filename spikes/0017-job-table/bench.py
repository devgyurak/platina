"""Spike 0017: what the job table costs (throwaway; see the write-up). It runs the statements of
``platina.sql.dialects.postgresql.jobs`` as the engine sends them.

    uv run python spikes/0017-job-table/bench.py [wal|take|blocked|keys|decide|snapshot|drain|cleanup|steady]
"""

import json
import statistics
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg

from platina.core.engine.dialect import CompiledSQL
from platina.migrate import apply_internal_schema, expire_jobs, retry_job, skip_job
from platina.sql.dialects.postgresql import jobs

RESULTS = Path(__file__).resolve().parent / "results"
SERVER = "host=localhost port=26433 user=platina password=platina dbname="
DSN = SERVER + "spike0017"
LEASE = timedelta(seconds=120)
PAYLOAD = json.dumps(
    {
        "order_id": "0198c0de-0000-7000-8000-000000000001",
        "user_id": "0198c0de-0000-7000-8000-000000000002",
        "total": {"amount": "129.90", "currency": "EUR"},
        "paid_at": "2026-12-25T10:00:00.000000+00:00",
        "method": "card",
    }
)
COMMIT = CompiledSQL("COMMIT")


def connect():
    return psycopg.connect(DSN, autocommit=True)


def empty(conn) -> None:
    conn.execute(
        "TRUNCATE platina_internal.job, platina_internal.event_log, platina_internal.consumer, "
        "platina_internal.run_claim"
    )


def batch(conn, *statements):
    """One round trip, as a runner sends it; the cursor of the second statement."""
    with conn.pipeline():
        cursors = [conn.execute(one.sql, one.params) for one in statements]
    return cursors[1]


def emit(conn, count: int, keys: int = 0) -> None:
    """Events, one transaction each."""
    for n in range(count):
        conn.execute(
            "INSERT INTO platina_internal.event_log (type, aggregate, aggregate_id, "
            "aggregate_version, position, payload) VALUES ('shop.Paid', 'shop.Order', %s, 1, 0, %s)",
            (str(n % keys if keys else n), PAYLOAD),
        )


def hand_out(conn, handler: str, limit: int = 1000) -> int:
    row = batch(conn, jobs.BEGIN, jobs.hand_out(handler, ["shop.Paid"], limit), COMMIT).fetchone()
    return jobs.handed_out(row).seen


def look(conn, handler: str, limit: int):
    """What a worker sends once: the jobs it got, and how many were put aside."""
    with conn.pipeline():
        conn.execute(jobs.BEGIN.sql)
        rest, one = jobs.rest_jobs(handler), jobs.take_jobs([handler], limit, LEASE)
        aside, taken = conn.execute(rest.sql, rest.params), conn.execute(one.sql, one.params)
        conn.execute("COMMIT")
    return [jobs.taken_job(row) for row in taken.fetchall()], len(aside.fetchall())


def take(conn, handler: str, limit: int):
    """It looks again while it only put jobs aside, as a worker does."""
    while True:
        found, aside = look(conn, handler, limit)
        if found or not aside:
            return found


def end(conn, job) -> None:
    batch(conn, jobs.BEGIN, *jobs.end_job(job), COMMIT)


def finish(conn, job) -> None:
    """The claim of the use case's run, and then the mark."""
    batch(
        conn,
        CompiledSQL("BEGIN ISOLATION LEVEL SERIALIZABLE"),
        CompiledSQL("INSERT INTO platina_internal.run_claim (id) VALUES (%s)", (f"job:{job.id}",)),
        COMMIT,
    )
    end(conn, job)


def fill(
    conn, rows: int, *, done: bool = False, handler: str = "h", dead_heads: int = 0, keys: int = 0
) -> None:
    """Jobs with a key each, or ``keys`` keys, or ``dead_heads`` keys whose first job is dead."""
    conn.execute(
        """INSERT INTO platina_internal.job
           (handler, type, key, payload, stored_at, due_at, attempts, began_at, done_at, dead_at)
        SELECT %(handler)s, 'shop.Paid',
               'shop.Order:' || CASE WHEN %(keys)s > 0 THEN n %% %(keys)s ELSE n END,
               %(payload)s::jsonb, at, at, CASE WHEN %(done)s OR n < %(heads)s THEN 1 ELSE 0 END, at, CASE WHEN %(done)s THEN at END,
               CASE WHEN n < %(heads)s THEN at END
        FROM generate_series(0, %(rows)s::bigint - 1) n,
             LATERAL (SELECT now() - interval '4 days' + n * %(step)s) t (at) ORDER BY n""",
        {"handler": handler, "rows": rows, "done": done, "heads": dead_heads, "keys": keys or dead_heads, "payload": PAYLOAD,
         "step": timedelta(days=4) / rows},
    )  # fmt: skip
    if done:
        conn.execute(
            "INSERT INTO platina_internal.run_claim SELECT 'job:' || id FROM platina_internal.job"
        )
    conn.execute("VACUUM (ANALYZE) platina_internal.job, platina_internal.run_claim")
    conn.execute("CHECKPOINT")


def lsn(conn) -> int:
    return int(
        conn.execute("SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(), '0/0')").fetchone()[0]
    )


def spread(taken: list[float]) -> dict:
    taken = sorted(taken)
    if not taken:
        return {"n": 0}
    return {
        "n": len(taken),
        "p50": round(statistics.median(taken), 2),
        "p99": round(taken[int(len(taken) * 0.99)], 2),
        "max": round(taken[-1], 2),
    }


def timed(action) -> tuple[float, object]:
    began = time.perf_counter()
    found = action()
    return (time.perf_counter() - began) * 1000, found


def report(out: list, **row) -> None:
    out.append(row)
    print(row, flush=True)


# ------------------------------------------------------------------ 1. WAL


def wal() -> list[dict]:
    """Bytes for each step of a job, without full-page images."""
    out: list[dict] = []
    count = 5_000
    with connect() as conn:
        conn.execute("ALTER SYSTEM SET full_page_writes = off")
        conn.execute("SELECT pg_reload_conf()")
        time.sleep(0.5)
        try:
            for size in (1, 100):
                empty(conn)
                fill(conn, 200_000, done=True)
                marks = [lsn(conn)]
                emit(conn, count)
                marks.append(lsn(conn))
                while hand_out(conn, "h", size):
                    pass
                marks.append(lsn(conn))
                taken = []
                while found := take(conn, "h", 1 if size == 1 else 10):
                    taken += found
                marks.append(lsn(conn))
                for job in taken:
                    conn.execute(
                        "INSERT INTO platina_internal.run_claim (id) VALUES (%s)",
                        (f"job:{job.id}",),
                    )
                marks.append(lsn(conn))
                for job in taken:
                    end(conn, job)
                marks.append(lsn(conn))
                expire_jobs(DSN, older_than=timedelta(days=1))
                marks.append(lsn(conn))
                steps = ("event", "hand_out", "take", "claim", "done")
                report(
                    out, events_per_pass=size, jobs=len(taken),
                    **{
                        name: round((after - before) / count)
                        for name, before, after in zip(steps, marks, marks[1:], strict=False)
                    },
                    expire=round((marks[-1] - marks[-2]) / 200_000),
                )  # fmt: skip
        finally:
            conn.execute("ALTER SYSTEM RESET full_page_writes")
            conn.execute("SELECT pg_reload_conf()")
    return out


# ------------------------------------------------------------------ 2. a take


def takes(conn, handler: str = "h", times: int = 200, limit: int = 10) -> dict:
    found = [timed(lambda: look(conn, handler, limit)[0]) for _ in range(times)]
    return spread([ms for ms, _ in found]) | {"taken": sum(len(rows) for _, rows in found)}


def explain(conn, handler: str = "h") -> list[str]:
    one = jobs.take_jobs([handler], 10, LEASE)
    with conn.transaction(force_rollback=True):
        rows = conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + one.sql, one.params).fetchall()
    return [line for (line,) in rows]


def backlog() -> list[dict]:
    """With 1,000,000 jobs that are done, that wait, or both."""
    out: list[dict] = []
    with connect() as conn:
        for name, done, waiting in (
            ("nothing", 0, 0), ("1M done", 1_000_000, 0), ("1M waiting", 0, 1_000_000),
            ("1M done, 1M waiting", 1_000_000, 1_000_000),
        ):  # fmt: skip
            empty(conn)
            if done:
                fill(conn, done, done=True)
            if waiting:
                fill(conn, waiting)
            report(out, table=name, **takes(conn), plan=explain(conn))
    return out


def blocked() -> list[dict]:
    """Jobs that are due but wait behind a dead one, older than the 1,000 that can be done."""
    out: list[dict] = []
    with connect() as conn:
        for heads, rows in (
            (1, 1_000), (1, 10_000), (1, 100_000), (100, 10_000), (1_000, 100_000), (10_000, 20_000)
        ):  # fmt: skip
            empty(conn)
            fill(conn, rows, dead_heads=heads)
            conn.execute(
                "INSERT INTO platina_internal.job (handler, key, payload) "
                "SELECT 'h', 'free:' || n, %s::jsonb FROM generate_series(1, 1000) n",
                (PAYLOAD,),
            )
            first = takes(conn, times=100)
            report(
                out, dead_keys=heads, blocked=rows - heads, beside_1000_free=first,
                nothing_free=takes(conn, times=50), plan=explain(conn),
            )  # fmt: skip
    return out


def keys() -> list[dict]:
    """Few keys with many jobs each, nobody dead: 300 looks, and each job is done before the next."""
    out: list[dict] = []
    with connect() as conn:
        for done, waiting, count in (
            (0, 10_000, 1), (100_000, 10_000, 1), (0, 100_000, 1), (0, 100_000, 5), (0, 100_000, 50),
            (0, 100_000, 1_000), (1_000_000, 100_000, 1), (0, 1_000_000, 5),
        ):  # fmt: skip
            empty(conn)
            if done:
                fill(conn, done, done=True, keys=count)
            fill(conn, waiting, keys=count)
            ms, finished, aside, began = [], 0, 0, time.perf_counter()
            for _ in range(300):
                spent, (found, moved) = timed(lambda: look(conn, "h", 10))
                ms.append(spent)
                aside += moved
                for job in found:
                    end(conn, job)
                finished += len(found)
            report(
                out, done=done, waiting=waiting, keys=count, look_ms=spread(ms), finished=finished,
                put_aside=aside, seconds=round(time.perf_counter() - began, 2), plan=explain(conn),
            )  # fmt: skip
    return out


def decide() -> list[dict]:
    """20,000 jobs behind a dead one, four workers, and a decision while they put jobs aside: every
    job has to be done, in order, and none may wait for an hour."""
    out: list[dict] = []
    for turn in range(20):
        with connect() as conn:
            empty(conn)
            fill(conn, 20_000, dead_heads=1)
            ((dead,),) = conn.execute(
                "SELECT seq FROM platina_internal.job WHERE dead_at IS NOT NULL"
            ).fetchall()
        stop, order, guard = time.perf_counter() + 6, [], threading.Lock()

        def work(stop=stop, order=order, guard=guard) -> None:
            with connect() as own:
                while time.perf_counter() < stop and len(order) < 300:
                    for job in take(own, "h", 10):
                        with guard:
                            order.append(job.seq)
                        end(own, job)

        threads = [threading.Thread(target=work) for _ in range(4)]
        for one in threads:
            one.start()
        time.sleep(0.02 + turn * 0.03)
        (retry_job, skip_job)[turn % 2](DSN, dead, reason="spike")
        for one in threads:
            one.join()
        first = dead + turn % 2
        report(
            out, round=turn, done=len(order), in_order=order == [*range(first, first + len(order))]
        )
    return out


# ------------------------------------------------------------------ 3. an old snapshot


def snapshot() -> list[dict]:
    """400 jobs a second for 300 s, each made, taken and done, while another transaction holds an old
    snapshot, and for 60 s while none does."""
    out: list[dict] = []
    for held in (False, True):
        with connect() as conn, connect() as other:
            empty(conn)
            fill(conn, 200_000, done=True)
            if held:
                other.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
                other.execute("SELECT 1 FROM platina_internal.job LIMIT 1").fetchone()
            began = time.perf_counter()
            tenths: list[list[float]] = [[] for _ in range(30)]
            done = 0
            while (at := time.perf_counter() - began) < (300 if held else 60):
                due = int(at * 400) - done
                if due < 10:
                    time.sleep(0.005)
                    continue
                conn.execute(
                    "INSERT INTO platina_internal.job (handler, key, payload) SELECT 'h', "
                    "gen_random_uuid()::text, %s::jsonb FROM generate_series(1, 10)",
                    (PAYLOAD,),
                )
                ms, found = timed(lambda conn=conn: take(conn, "h", 10))
                tenths[int(at / 10)].append(ms)
                for job in found:
                    end(conn, job)
                done += len(found)
            report(out, old_snapshot=held, done=done, by_10s=[spread(one) for one in tenths if one])
            if held:
                other.execute("ROLLBACK")
    return out


# ------------------------------------------------------------------ 4. throughput


def drain() -> list[dict]:
    """Workers that empty a backlog of 20,000: a take of up to ten, then each job's two commits."""
    out: list[dict] = []
    for turn in range(3):
        for workers in (1, 4, 16):
            with connect() as conn:
                empty(conn)
                fill(conn, 200_000, done=True)
                fill(conn, 20_000)
            counts, ms = [0] * workers, [[] for _ in range(workers)]

            def work(n: int, counts=counts, ms=ms) -> None:
                with connect() as own:
                    while True:
                        spent, found = timed(lambda: take(own, "h", 10))
                        ms[n].append(spent)
                        if not found:
                            return
                        for job in found:
                            finish(own, job)
                        counts[n] += len(found)

            threads = [threading.Thread(target=work, args=(n,)) for n in range(workers)]
            began = time.perf_counter()
            for one in threads:
                one.start()
            for one in threads:
                one.join()
            seconds = time.perf_counter() - began
            report(
                out, round=turn, workers=workers, jobs=sum(counts),
                per_second=round(sum(counts) / seconds),
                take_ms=spread([one for mine in ms for one in mine]),
            )  # fmt: skip
    return out


# ------------------------------------------------------------------ 5. cleanup


def cleanup() -> list[dict]:
    """1,000,000 done jobs of four days, two of them old, beside 200 jobs a second."""
    out: list[dict] = []
    for turn in range(3):
        with connect() as conn:
            empty(conn)
            fill(conn, 1_000_000, done=True)
            stop = threading.Event()
            cycles: list[tuple[float, float]] = []

            def work(stop=stop, cycles=cycles) -> None:
                with connect() as own:
                    due = time.perf_counter()
                    while not stop.is_set():
                        time.sleep(max(0.0, due - time.perf_counter()))
                        own.execute(
                            "INSERT INTO platina_internal.job (handler, key, payload) "
                            "VALUES ('h', gen_random_uuid()::text, %s)",
                            (PAYLOAD,),
                        )
                        for job in take(own, "h", 1):
                            finish(own, job)
                        cycles.append((due, (time.perf_counter() - due) * 1000))
                        due += 4 / 200

            threads = [threading.Thread(target=work) for _ in range(4)]
            for one in threads:
                one.start()
            quiet = time.perf_counter()
            time.sleep(10)
            began, before = time.perf_counter(), lsn(conn)
            gone = expire_jobs(DSN, older_than=timedelta(days=2))
            ended, after = time.perf_counter(), lsn(conn)
            time.sleep(1)
            stop.set()
            for one in threads:
                one.join()
            report(
                out, round=turn, removed=gone, seconds=round(ended - began, 2),
                wal_mb=round((after - before) / 1e6, 1),
                quiet=spread([ms for at, ms in cycles if quiet <= at < began]),
                during=spread([ms for at, ms in cycles if began <= at < ended]),
            )  # fmt: skip
    return out


def steady() -> list[dict]:
    """20 cycles of 100,000 jobs made, taken and done, and a cleanup that keeps two cycles."""
    out: list[dict] = []
    sizes = []
    with connect() as conn:
        empty(conn)
        for _ in range(20):
            conn.execute(
                "INSERT INTO platina_internal.job (handler, key, payload) SELECT 'h', "
                "gen_random_uuid()::text, %s::jsonb FROM generate_series(1, 100000)",
                (PAYLOAD,),
            )
            while found := take(conn, "h", 5_000):
                conn.execute(
                    "UPDATE platina_internal.job SET done_at = now() WHERE seq = ANY(%s)",
                    ([job.seq for job in found],),
                )
                conn.execute(
                    "INSERT INTO platina_internal.run_claim SELECT 'job:' || i FROM unnest(%s::text[]) i",
                    ([job.id for job in found],),
                )
            conn.execute(
                "UPDATE platina_internal.job SET done_at = done_at - interval '1 day' "
                "WHERE done_at IS NOT NULL"
            )
            expire_jobs(DSN, older_than=timedelta(days=2, hours=12))
            conn.execute("VACUUM platina_internal.job, platina_internal.run_claim")
            sizes.append(
                conn.execute(
                    "SELECT pg_table_size('platina_internal.job') / 1000000, "
                    "pg_indexes_size('platina_internal.job') / 1000000, "
                    "pg_total_relation_size('platina_internal.run_claim') / 1000000"
                ).fetchone()
            )
    report(out, table_indexes_claims_mb=sizes)
    return out


PARTS = {
    "wal": wal, "take": backlog, "blocked": blocked, "keys": keys, "decide": decide, "snapshot": snapshot, "drain": drain,
    "cleanup": cleanup, "steady": steady,
}  # fmt: skip

if __name__ == "__main__":
    with psycopg.connect(SERVER + "platina", autocommit=True) as server:
        if not server.execute("SELECT 1 FROM pg_database WHERE datname = 'spike0017'").fetchone():
            server.execute("CREATE DATABASE spike0017")
    apply_internal_schema(DSN)
    RESULTS.mkdir(exist_ok=True)
    for part in sys.argv[1:] or PARTS:
        print(f"== {part} at {datetime.now(UTC):%H:%M}", flush=True)
        (RESULTS / f"{part}.json").write_text(json.dumps(PARTS[part](), indent=1))
