"""Shared helpers of spike 0015 (throwaway; see the write-up): the server, sessions, diagnostics.

The spike owns one container, platina-spike-0015-pg on port 26434, recreated for every
configuration. Nothing here touches the containers of docker-compose.yml. Remove it with
    docker rm -f -v platina-spike-0015-pg
"""

import json
import subprocess
import time
from pathlib import Path

import psycopg

NAME = "platina-spike-0015-pg"
PORT = 26434
IMAGE = "postgres:18"
RESULTS = Path(__file__).resolve().parent / "results"
SERIALIZABLE = "BEGIN ISOLATION LEVEL SERIALIZABLE"


def dsn(dbname: str = "platina") -> str:
    return f"host=localhost port={PORT} user=platina password=platina dbname={dbname}"


def connect(dbname: str = "platina", **kwargs) -> psycopg.Connection:
    """BEGIN and COMMIT are sent by hand, so every round trip is visible in the scripts."""
    return psycopg.connect(dsn(dbname), autocommit=True, prepare_threshold=None, **kwargs)


def remove() -> None:
    subprocess.run(["docker", "rm", "-f", "-v", NAME], capture_output=True, check=False)


def start(settings: dict[str, object] | None = None) -> None:
    """A fresh server with default durability."""
    remove()
    options = [arg for k, v in (settings or {}).items() for arg in ("-c", f"{k}={v}")]
    run = ["docker", "run", "-d", "--name", NAME, "-p", f"{PORT}:5432"]
    for variable in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
        run += ["-e", f"{variable}=platina"]
    run += [IMAGE, "postgres", *options]
    subprocess.run(run, capture_output=True, check=True)
    wait()


def restart() -> None:
    subprocess.run(["docker", "restart", NAME], capture_output=True, check=True)
    wait()


def wait() -> None:
    ready = 0
    deadline = time.monotonic() + 60
    while ready < 3:  # the image starts a temporary server first, which does not listen on TCP
        try:
            connect(connect_timeout=2).close()
            ready += 1
        except psycopg.OperationalError:
            ready = 0
            if time.monotonic() > deadline:
                raise
        time.sleep(0.3)


def limit_memory(megabytes: int) -> None:
    """From now on the operating system refuses a new backend more address space than this."""
    limit = f"--as={megabytes * 1024 * 1024}"
    command = ["docker", "exec", "-u", "postgres", NAME, "prlimit", "--pid", "1", limit]
    subprocess.run(command, check=True)


def sizes(conn: psycopg.Connection) -> dict[str, int]:
    """The capacity of the shared SSI pools, from the formulas of predicate.c (18.6)."""
    names = (
        "max_connections",
        "autovacuum_worker_slots",
        "max_worker_processes",
        "max_wal_senders",
        "max_prepared_transactions",
        "max_pred_locks_per_transaction",
    )
    values = {n: int(conn.execute(f"SHOW {n}").fetchone()[0]) for n in names}
    slots = sum(values[n] for n in names[:5]) + 2  # MaxBackends + max_prepared_xacts
    return {
        "slots": slots,
        "sxacts": 10 * slots,
        "rw_conflicts": 50 * slots,
        "lock_targets": values["max_pred_locks_per_transaction"] * slots,
        "locks": 2 * values["max_pred_locks_per_transaction"] * slots,
    }


def failure(run, *args) -> psycopg.Error | None:
    try:
        run(*args)
    except psycopg.Error as error:
        return error
    return None


def rollback(conn: psycopg.Connection) -> None:
    conn.execute("ROLLBACK")


def close_all(conns) -> None:
    for conn in conns:
        conn.close()


def show(error: psycopg.Error | None) -> str:
    if error is None:
        return "ok"
    d = error.diag
    return f"{d.sqlstate} {d.message_primary} [{d.source_file}:{d.source_line} {d.source_function}]"


def save(name: str, records: list[dict]) -> None:
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / name).open("a") as f:
        f.writelines(json.dumps(r, default=str) + "\n" for r in records)
