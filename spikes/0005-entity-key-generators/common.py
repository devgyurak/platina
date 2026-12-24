"""Shared helpers for spike 0005 (throwaway; never imported by src/ or tests/).

Copied in part from spike 0003's common.py (connections, COPY, jsonl, median); everything this
spike creates in the shared database is prefixed k5_.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import psycopg

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"

SERIALIZATION_FAILURE = "40001"
DEADLOCK = "40P01"

APP = "k5"  # application_name of every connection of this spike (the host monitor excludes it)


def dsn(port: int) -> str:
    return f"host=localhost port={port} user=platina password=platina dbname=platina"


def connect(port: int, *, autocommit: bool = True, app: str = APP) -> psycopg.Connection[Any]:
    # prepare_threshold=None: no server-side prepared statements, so no switch to generic plans
    return psycopg.connect(
        dsn(port), autocommit=autocommit, prepare_threshold=None, application_name=app
    )


def copy_rows(conn: psycopg.Connection[Any], table: str, cols: str, rows: Any) -> None:
    with conn.cursor() as cur, cur.copy(f"COPY {table} ({cols}) FROM STDIN") as cp:  # type: ignore[arg-type]
        for row in rows:
            cp.write_row(row)


def write_jsonl(name: str, records: list[dict[str, Any]]) -> Path:
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / name
    with path.open("a") as f:
        for r in records:
            f.write(json.dumps(r, default=str) + "\n")
    return path


def read_jsonl(name: str) -> list[dict[str, Any]]:
    path = RESULTS / name
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def median(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return float("nan")
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def percentile(xs: list[float], p: float) -> float:
    if not xs:
        return float("nan")
    s = sorted(xs)
    k = min(len(s) - 1, max(0, round(p / 100 * (len(s) - 1))))
    return s[k]


def settings(conn: psycopg.Connection[Any]) -> dict[str, str]:
    names = (
        "shared_buffers",
        "checkpoint_timeout",
        "max_wal_size",
        "fsync",
        "full_page_writes",
        "synchronous_commit",
        "wal_compression",
        "max_pred_locks_per_transaction",
        "max_pred_locks_per_page",
        "max_pred_locks_per_relation",
        "autovacuum",
    )
    rows = conn.execute(
        "SELECT name, setting || coalesce(unit, '') FROM pg_settings WHERE name = ANY(%s)",
        (list(names),),
    ).fetchall()
    return {r[0]: r[1] for r in rows}
