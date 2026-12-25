"""Spike 0015, questions 4 and 5: 53200 at COMMIT, and what else 53200 can mean.

commit       fills a pool while a transaction is open, then commits it, and reads its outcome from
             another session. Without deferred triggers COMMIT needs nothing from the pools.
diagnostics  provokes every kind of 53200 that ordinary SQL can reach, runs the same transaction
             again with nothing else on the server, and prints the fields psycopg has.
korean       the same errors with lc_messages = ko_KR.UTF-8.

Run from the root of the repository (about 1 minute; it starts its own container):
    uv run python spikes/0015-ssi-out-of-memory/meaning.py [experiment ...]
"""

import random
import subprocess
import sys

import psycopg
from common import (
    NAME,
    SERIALIZABLE,
    close_all,
    connect,
    failure,
    limit_memory,
    restart,
    rollback,
    save,
    show,
    start,
)

ROWS = 300_000
SCHEMA = f"""
DROP TABLE IF EXISTS child, parent, big, t, noted, plain;
CREATE TABLE parent (id int PRIMARY KEY);
INSERT INTO parent SELECT n FROM generate_series(1, 1000) n;
CREATE TABLE child (id int, parent_id int NOT NULL
    REFERENCES parent DEFERRABLE INITIALLY DEFERRED);
CREATE TABLE big (id int PRIMARY KEY, v int NOT NULL);
INSERT INTO big SELECT n, n FROM generate_series(1, {ROWS}) n;
CREATE TABLE t (v int);
INSERT INTO t SELECT n FROM generate_series(1, 100) n;
CREATE TABLE noted (id int);
CREATE TABLE plain (id int);
CREATE OR REPLACE FUNCTION write_t() RETURNS trigger LANGUAGE plpgsql AS
    $$ BEGIN INSERT INTO t VALUES (new.id); RETURN NULL; END $$;
CREATE CONSTRAINT TRIGGER noted_t AFTER INSERT ON noted DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION write_t();
VACUUM ANALYZE;
"""


def prepare() -> None:
    with connect() as conn:
        for statement in split(SCHEMA):
            conn.execute(statement)


def split(script: str) -> list[str]:
    """The statements of the schema; VACUUM cannot run in one string with the others."""
    head, vacuum, _ = script.partition("VACUUM ANALYZE;")
    return [head, vacuum]


def fill_locks():
    """One open SERIALIZABLE transaction, and readers of other rows that commit until the table
    of predicate locks has no entry left: single rows take what a larger read could not."""
    held, reader = connect(), connect()
    held.execute(f"{SERIALIZABLE}; SELECT 1 FROM noted")
    rng = random.Random(15)
    for rows in (30, 1):
        failures = 0
        while failures < 10:
            ids = ", ".join(str(rng.randrange(1, ROWS)) for _ in range(rows))
            query = f"{SERIALIZABLE}; SELECT sum(v) FROM big WHERE id IN ({ids}); COMMIT"
            failures += failure(reader.execute, query) is not None
            rollback(reader)
    reader.close()
    return [held]


def fill_conflicts():
    """Twenty open readers of t, and writers of t that commit until one fails."""
    readers = [connect() for _ in range(20)]
    for conn in readers:
        conn.execute(SERIALIZABLE)
        conn.execute("SELECT count(*) FROM t")
    writer = connect()
    while failure(writer.execute, f"{SERIALIZABLE}; INSERT INTO t VALUES (0); COMMIT") is None:
        pass
    writer.close()
    return readers


# --------------------------------------------------------------------------------- question 4


PLAIN = "SELECT v FROM big WHERE id = 1; INSERT INTO plain VALUES (1)"
CASES = {
    # name: (what fills the pool, the statements before COMMIT, the table to look at)
    "locks, deferred foreign key": (fill_locks, "INSERT INTO child VALUES (1, 7)", "child"),
    "conflicts, deferred trigger": (fill_conflicts, "INSERT INTO noted VALUES (1)", "noted"),
    "locks, no deferred work": (fill_locks, PLAIN, "plain"),
    "conflicts, no deferred work": (fill_conflicts, PLAIN, "plain"),
}


def commit() -> None:
    start()
    prepare()
    for name, (fill, before, table) in CASES.items():
        for repetition in range(1, 6):
            conn, other = connect(), connect()
            other.execute(f"TRUNCATE {table}")
            conn.execute(SERIALIZABLE)
            conn.execute(before)
            xid = conn.execute("SELECT pg_current_xact_id()::text").fetchone()[0]
            full = fill()
            error = failure(conn.execute, "COMMIT")
            state = conn.info.transaction_status.name
            outcome = other.execute("SELECT pg_xact_status(%s::xid8)", [xid]).fetchone()[0]
            rows = other.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            close_all([*full, conn, other])
            record = {
                "case": name,
                "repetition": repetition,
                "commit": show(error),
                "context": error and error.diag.context,
                "transaction_status_after": state,
                "pg_xact_status": outcome,
                "rows_visible": rows,
            }
            print("  ", record)
            save("meaning.jsonl", [record])


# --------------------------------------------------------------------------------- question 5


FIELDS = (
    "severity_nonlocalized",
    "sqlstate",
    "message_primary",
    "message_detail",
    "message_hint",
    "source_file",
    "source_line",
    "source_function",
)


def describe(name: str, error: psycopg.Error | None, alone: psycopg.Error | None) -> None:
    found = {} if error is None else {f: getattr(error.diag, f) for f in FIELDS}
    print(f"\n   {name}: {type(error).__module__}.{type(error).__name__}")
    for field, value in found.items():
        print(f"      {field:22} {value}")
    print(f"      the same again, alone  {show(alone)}")
    save("meaning.jsonl", [{"case": name, **found, "again_alone": show(alone)}])


def attempt(sql: str, setup: str = "SELECT 1") -> psycopg.Error | None:
    with connect() as conn:
        conn.execute(setup)
        conn.execute(SERIALIZABLE)
        error = failure(conn.execute, sql)
        rollback(conn)
    return error


KOREAN = "SET lc_messages = 'ko_KR.UTF-8'"
READ = "SELECT v FROM big WHERE id = 299999"
WRITE = "INSERT INTO t VALUES (1)"
MANY_LOCKS = "SELECT count(pg_advisory_xact_lock(n)) FROM generate_series(1, 1000000) n"
ONE_LOCK = "SELECT pg_advisory_xact_lock(-1)"
MEMORY = """SELECT count(*) FROM
    (SELECT DISTINCT repeat(n::text, 100) FROM generate_series(1, 3000000) n) d"""
PREPARE = "PREPARE TRANSACTION 'two'"


def diagnostics(setup: str = "SELECT 1") -> None:
    start({"max_prepared_transactions": 1})
    prepare()
    if setup == KOREAN:
        locale = ["localedef", "-i", "ko_KR", "-f", "UTF-8", "ko_KR.UTF-8"]
        subprocess.run(["docker", "exec", NAME, *locale], check=True)
        restart()  # the running server does not see a new locale
    full = fill_locks()
    error = attempt(READ, setup)
    close_all(full)
    describe("predicate lock table full", error, attempt(READ))

    full = fill_conflicts()
    error = attempt(WRITE, setup)
    with connect() as conn:
        conn.execute(setup)
        potential = failure(conn.execute, f"{SERIALIZABLE} READ ONLY; SELECT 1")
    close_all(full)
    describe("RWConflictPool empty", error, attempt(WRITE))
    describe("RWConflictPool empty, read only transaction", potential, attempt("SELECT 1"))

    describe("max_locks_per_transaction", attempt(MANY_LOCKS, setup), attempt(MANY_LOCKS))
    # Session locks stay after the statement that fails. No new session could connect now.
    with connect() as conn, connect() as victim:
        victim.execute(setup)
        n = 0
        while failure(conn.execute, f"SELECT pg_advisory_lock({n})") is None:
            n += 1
        error = failure(victim.execute, f"{SERIALIZABLE}; {ONE_LOCK}")
    describe(f"max_locks, {n} locks held by another session", error, attempt(ONE_LOCK))

    with connect() as conn:
        conn.execute(f"{SERIALIZABLE}; INSERT INTO noted VALUES (0); PREPARE TRANSACTION 'one'")
        error = attempt(PREPARE, setup)
        conn.execute("ROLLBACK PREPARED 'one'")
        describe("max_prepared_transactions", error, attempt(PREPARE))
        conn.execute("ROLLBACK PREPARED 'two'")

    limit_memory(1000)
    generous = f"{setup}; SET work_mem = '4GB'; SET hash_mem_multiplier = 1"
    default = attempt(MEMORY, setup)
    describe(
        "the operating system gives no memory",
        attempt(MEMORY, generous),
        attempt(MEMORY, generous),
    )
    print(f"      the same with the default work_mem: {show(default)}")


EXPERIMENTS = {
    "commit": commit,
    "diagnostics": diagnostics,
    "korean": lambda: diagnostics(KOREAN),
}

if __name__ == "__main__":
    for name in sys.argv[1:] or EXPERIMENTS:
        print(f"\n{name}")
        EXPERIMENTS[name]()
