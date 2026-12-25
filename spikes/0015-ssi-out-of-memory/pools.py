"""Spike 0015, questions 1, 2 and 6: fill the shared pools of SSI, one pinned step at a time.

Every experiment is single-threaded: the interleaving is the order of the statements, so the
number at which the pool is empty can be compared with the size computed from the source.

Run from the root of the repository (about 5 minutes; it starts its own container):
    uv run python spikes/0015-ssi-out-of-memory/pools.py [experiment ...]
"""

import random
import sys
import time

import psycopg
from common import SERIALIZABLE, close_all, connect, failure, rollback, save, show, sizes, start

BIG = 1_000_000
SCHEMA = f"""
DROP TABLE IF EXISTS t, log, big;
CREATE TABLE t (id bigint GENERATED ALWAYS AS IDENTITY, v int NOT NULL);
INSERT INTO t (v) SELECT n FROM generate_series(1, 100) n;
CREATE TABLE log (v int NOT NULL);
CREATE TABLE big (id int PRIMARY KEY, v int NOT NULL);
INSERT INTO big SELECT n, n FROM generate_series(1, {BIG}) n;
ANALYZE t, big;
"""


def fresh(settings=None) -> dict[str, int]:
    start(settings)
    with connect() as conn:
        conn.execute(SCHEMA)
        conn.execute("VACUUM big")
        found = sizes(conn)
    print(f"\n   settings {settings or 'default'} -> {found}")
    return found


def reads_t(conn) -> None:
    conn.execute("SELECT count(*) FROM t")  # a sequential scan: one lock on the whole relation


def writes_t(conn) -> None:
    conn.execute("INSERT INTO t (v) VALUES (0)")


def begin(conn, work, mode: str = "") -> None:
    conn.execute(f"{SERIALIZABLE} {mode}")
    work(conn)


def transaction(conn, work) -> psycopg.Error | None:
    """One whole transaction; it is rolled back when a statement of it fails."""
    error = failure(begin, conn, work) or failure(conn.execute, "COMMIT")
    rollback(conn)  # only a warning after a commit
    return error


# --------------------------------------------------------------------------- RWConflictPool


def long_readers() -> None:
    """A: k transactions stay open after reading a table; writers of it come and commit."""
    print("\nA. k open readers of t, then writers of t, each committed before the next")
    for max_connections, readers in ((100, 5), (100, 6), (100, 20), (100, 50), (300, 20)):
        found = fresh({"max_connections": max_connections})
        pool = found["rw_conflicts"]
        open_readers = [connect() for _ in range(readers)]
        for conn in open_readers:
            begin(conn, reads_t)
        writer = connect()
        limit = 4000
        first, error = None, None
        for n in range(1, limit + 1):
            error = transaction(writer, writes_t)
            if error is not None:
                first = n
                break
        # No more than `sxacts` transactions are remembered one by one; older ones are summarized.
        predicted = pool // readers + 1
        predicted = predicted if predicted < found["sxacts"] - readers else None
        record = {
            "experiment": "long_readers",
            "max_connections": max_connections,
            "readers": readers,
            "pool": pool,
            "predicted_first_failure": predicted,
            "first_failing_writer": first,
            "error": show(error),
        }
        if first is not None:
            again = []
            for _ in range(20):
                time.sleep(0.05)
                again.append(transaction(writer, writes_t) is None)
            other = transaction(writer, lambda c: c.execute("INSERT INTO log VALUES (1)"))
            relaxed = connect()
            relaxed.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
            repeatable = failure(writes_t, relaxed)
            relaxed.close()
            read_only = connect()
            potential = failure(begin, read_only, reads_t, "READ ONLY")
            read_only.close()
            rollback(open_readers[0])
            after = sum(transaction(writer, writes_t) is None for _ in range(10))
            record |= {
                "retries_ok_while_open": f"{sum(again)}/20",
                "write_of_an_unread_table": show(other),
                "same_write_in_repeatable_read": show(repeatable),
                "read_only_serializable": show(potential),
                "ok_after_one_reader_ended": f"{after}/10",
            }
        close_all([*open_readers, writer])
        print("  ", record)
        save("pools.jsonl", [record])


def all_active() -> None:
    """B: n transactions, all open, each reads the table and then writes it. None commits."""
    print("\nB. n active transactions: all read t, then all write t")
    for max_connections, n in ((100, 82), (100, 83), (100, 95), (300, 130), (300, 131)):
        pool = fresh({"max_connections": max_connections})["rw_conflicts"]
        conns = [connect() for _ in range(n)]
        for conn in conns:
            begin(conn, reads_t)
        errors = [failure(writes_t, conn) for conn in conns]
        failed = [i for i, e in enumerate(errors, 1) if e is not None]
        commits = [
            failure(c.execute, "COMMIT") for c, e in zip(conns, errors, strict=True) if not e
        ]
        record = {
            "experiment": "all_active",
            "max_connections": max_connections,
            "active": n,
            "pool": pool,
            "conflicts_wanted": n * (n - 1),
            "predicted_first_failure": pool // (n - 1) + 1 if n * (n - 1) > pool else None,
            "first_failing_write": failed[0] if failed else None,
            "failed_writes": len(failed),
            "error": show(errors[failed[0] - 1]) if failed else "ok",
            "then_committed": sum(e is None for e in commits),
            "then_40001_at_commit": sum(e is not None and e.sqlstate == "40001" for e in commits),
        }
        close_all(conns)
        print("  ", record)
        save("pools.jsonl", [record])


# --------------------------------------------------------- what keeps committed transactions


def holder(kind: str):
    """One transaction that is open and idle for the whole experiment."""
    if kind == "none":
        return None
    conn = connect("other" if kind.endswith("other database") else "platina")
    if "beside a writer" in kind:  # without one, a READ ONLY transaction leaves SSI at once
        writer = connect()
        begin(writer, writes_t)
    level = {"SER": "SERIALIZABLE", "RR": "REPEATABLE READ", "RC": "READ COMMITTED"}[
        kind.split()[0]
    ]
    conn.execute(f"BEGIN ISOLATION LEVEL {level}" + (" READ ONLY" if "read only" in kind else ""))
    conn.execute("SELECT 1 FROM pg_class LIMIT 1")
    if "xid" in kind:
        conn.execute("SELECT pg_current_xact_id()")
    if "beside a writer" in kind:
        writer.execute("COMMIT")
        writer.close()
    return conn


HOLDERS = (
    "none",
    "SER snapshot",
    "SER read only",
    "SER read only, beside a writer",
    "SER xid",
    "RR snapshot",
    "RC xid",
    "RC xid, other database",
)


def chain(conns, count: int, work) -> tuple[int | None, psycopg.Error | None]:
    """count short transactions; the next one begins before the last one commits, as under load,
    so there is always an active SERIALIZABLE transaction. Each writes a row of its own."""

    def whole(conn) -> None:
        begin(conn, work)
        conn.execute("INSERT INTO log VALUES (1)")

    whole(conns[0])
    for n in range(2, count + 1):
        last, this = conns[n % 2], conns[(n + 1) % 2]
        error = failure(whole, this)
        failed = failure(last.execute, "COMMIT")
        if error or failed:
            close_all(conns)
            return n, error or failed
    return None, None


def held_back() -> None:
    """C, D: short transactions that commit, while one other transaction stays open."""
    print("\nC. 1000 committed readers of t, then up to 30 new writers of t (all left open)")
    print("D. transactions that read 30 random rows of big by primary key and commit")
    fresh({"max_connections": 100})
    with connect() as conn:
        conn.execute("CREATE DATABASE other")
    rng = random.Random(15)

    def reads_rows(conn) -> None:
        ids = [rng.randrange(BIG) for _ in range(30)]
        conn.execute("SELECT sum(v) FROM big WHERE id = ANY(%s)", [ids])

    for kind in HOLDERS:
        held = holder(kind)
        readers = [connect(), connect()]
        n, error = chain(readers, 1000, reads_t)
        writers = [connect() for _ in range(30)]
        first = None
        for i, conn in enumerate(writers, 1):
            error = error or failure(begin, conn, writes_t)
            if error is not None:
                first = i
                break
        close_all([*readers, *writers, *([held] if held else [])])
        time.sleep(0.5)
        record = {
            "experiment": "held_back_conflicts",
            "holder": kind,
            "committed_readers": 1000 if n is None else n,
            "first_failing_writer": first,
            "error": show(error),
        }
        print("   C", record)
        save("pools.jsonl", [record])

    for kind in HOLDERS:
        held = holder(kind)
        n, error = chain([connect(), connect()], 3000, reads_rows)
        record = {
            "experiment": "held_back_locks",
            "holder": kind,
            "first_failing_transaction": n,
            "error": show(error),
        }
        if n is not None:
            one = connect()
            record["simplest_read_of_another_table"] = show(transaction(one, reads_t))
            one.close()
        if held:
            held.close()
        time.sleep(0.5)
        with connect() as conn:
            record["after_the_holder_ended"] = show(transaction(conn, reads_t))
        print("   D", record)
        save("pools.jsonl", [record])


def active_locks() -> None:
    """E: the lock table filled by active transactions only, all of the same age."""
    print("\nE. 90 active transactions, each reads 30 rows of one more table per round")
    found = fresh({"max_connections": 100})
    with connect() as conn:
        for i in range(4):
            conn.execute(f"CREATE TABLE big{i} (LIKE big INCLUDING ALL)")
            conn.execute(f"INSERT INTO big{i} SELECT * FROM big WHERE id <= 300000")
            conn.execute(f"ANALYZE big{i}")
    rng = random.Random(15)
    conns = [connect() for _ in range(90)]
    for conn in conns:
        conn.execute(SERIALIZABLE)
    record = {"experiment": "active_locks", "targets": found["lock_targets"], "error": "ok"}
    for step in range(4 * len(conns)):
        table, session = divmod(step, len(conns))
        ids = [rng.randrange(1, 300_000) for _ in range(30)]
        query = f"SELECT sum(v) FROM big{table} WHERE id = ANY(%s)"
        error = failure(conns[session].execute, query, [ids])
        if error is not None:
            record |= {"failed_in_table": table + 1, "session": session + 1, "error": show(error)}
            break
    with connect() as conn:
        rows = conn.execute(
            "SELECT locktype, count(*) FROM pg_locks WHERE mode = 'SIReadLock' GROUP BY 1"
        ).fetchall()
        record["siread_locks"] = dict(rows)
    close_all(conns)
    print("  ", record)
    save("pools.jsonl", [record])


# ----------------------------------------------------------------------------------- sizing


def sizing() -> None:
    """F: which settings move the limits, and what they cost in shared memory."""
    print(
        "\nF. settings -> the failing transaction of A (20 readers) and D (one open SERIALIZABLE)"
    )
    for settings in (
        {},
        {"max_connections": 300},
        {"max_connections": 1000},
        {"max_prepared_transactions": 200},
        {"max_pred_locks_per_transaction": 256},
        {"max_pred_locks_per_transaction": 1024},
        {"max_pred_locks_per_transaction": 1024, "max_pred_locks_per_relation": 31},
        {"max_connections": 300, "max_pred_locks_per_transaction": 1024},
    ):
        found = fresh(settings)
        with connect() as conn:
            memory = dict(
                conn.execute(
                    """SELECT name, allocated_size FROM pg_shmem_allocations WHERE name IN
                    ('RWConflictPool', 'PredXactList', 'PREDICATELOCK hash',
                     'PREDICATELOCKTARGET hash')"""
                ).fetchall()
            )
            total = conn.execute("SHOW shared_memory_size").fetchone()[0]
        open_readers = [connect() for _ in range(20)]
        for conn in open_readers:
            begin(conn, reads_t)
        writer = connect()
        writers = next((n for n in range(1, 5001) if transaction(writer, writes_t)), None)
        close_all([*open_readers, writer])
        time.sleep(0.5)
        held = holder("SER snapshot")
        rng = random.Random(15)

        def reads_rows(conn, rng=rng) -> None:
            ids = [rng.randrange(BIG) for _ in range(30)]
            conn.execute("SELECT sum(v) FROM big WHERE id = ANY(%s)", [ids])

        n, error = chain([connect(), connect()], 12_000, reads_rows)
        held.close()
        record = {
            "experiment": "sizing",
            "settings": settings,
            **found,
            "pool_bytes": memory,
            "shared_memory_size": total,
            "A_first_failing_writer": writers,
            "D_first_failing_transaction": n,
            "D_error": show(error),
        }
        print("  ", record)
        save("pools.jsonl", [record])


EXPERIMENTS = {
    "long_readers": long_readers,
    "all_active": all_active,
    "held_back": held_back,
    "active_locks": active_locks,
    "sizing": sizing,
}

if __name__ == "__main__":
    for name in sys.argv[1:] or EXPERIMENTS:
        EXPERIMENTS[name]()
