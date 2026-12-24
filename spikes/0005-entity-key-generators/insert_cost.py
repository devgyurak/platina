"""M6 of spike 0005: insert cost of uuid4 vs uuid7 primary keys (durable profile, port 26433).

uv run python spikes/0005-entity-key-generators/insert_cost.py --port 26433 [--resume]
Raw per-phase records go to results/m6.jsonl.

Phases (each starts with CHECKPOINT, keys from the client):
  r1000  1,000 single-row inserts per second (8 workers x Poisson 125/s), 600 s
  k1     8 workers, one row per transaction, closed loop, 600 s
  k100   4 workers, 100 rows per transaction, closed loop, 600 s or a growth cap
Loads: 1x - per generator and run, one load for r1000 then k1, a fresh load for k100;
10x - one load per generator for r1000, k1, k100.
"""

from __future__ import annotations

import argparse
import multiprocessing as mp
import random
import shutil
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import common
import harness
import keys
import psycopg

ROWS = {"1x": 8_000_000, "10x": 80_000_000}
BATCH = 1_000_000
PHASES = {"r1000": (8, 1), "k1": (8, 1), "k100": (4, 100)}  # workers, rows per transaction
GROWTH_CAP = {"1x": 0.5, "10x": 0.1}  # k100 stops when the table has grown by this share
RATE = 1000.0
MIN_FREE_GIB = 30
WINDOW_S = 30

DDL = """
DROP TABLE IF EXISTS k5_ins;
CREATE TABLE k5_ins (
    id uuid PRIMARY KEY,
    user_id bigint NOT NULL,
    store_id int NOT NULL,
    status text NOT NULL,
    total numeric NOT NULL,
    version int NOT NULL
) WITH (autovacuum_enabled = false);
"""
SERVER_KEY = {"uuid7": "uuidv7()", "uuid4": "gen_random_uuid()"}
# tbucket (keys.py layout): the minute in 32 bits, then version 8 and 90 random bits taken from
# gen_random_uuid() (its hex digits 1-7 and 17-32 are random, digit 17 already carries the 10
# variant). Preloaded rows get past minutes at r1000's rate, TB_PER_MIN rows per minute in
# chronological order, the last ones in the minute before the preload started.
TB_PER_MIN = 60_000
_HEX = "replace(gen_random_uuid()::text, '-', '')"
TB_KEY = (
    "(lpad(to_hex({m_first} + ({off} + g - 1) / " + str(TB_PER_MIN) + "), 8, '0') || "
    f"left({_HEX}, 4) || '8' || left({_HEX}, 3) || right({_HEX}, 16))::uuid"
)


def log(msg: str) -> None:
    print(f"{datetime.now().strftime('%H:%M:%S')} {msg}", flush=True)


def free_gib() -> float:
    return shutil.disk_usage(Path.home()).free / 2**30


def preload(port: int, gen: str, rows: int) -> dict[str, Any]:
    mem0 = host_mem()
    t0 = time.perf_counter()
    with common.connect(port) as conn:
        conn.execute(DDL)  # type: ignore[arg-type]
        batch = min(BATCH, rows)
        m_first = keys.minute_now() - -(-rows // TB_PER_MIN)
        for b in range(rows // batch):
            key = (
                TB_KEY.format(m_first=m_first, off=b * batch)
                if gen == "tbucket"
                else SERVER_KEY[gen]
            )
            conn.execute(
                f"INSERT INTO k5_ins SELECT {key}, (random() * 100000)::bigint, "  # type: ignore[arg-type]
                f"(random() * 1000)::int, 'PENDING', 10, 1 FROM generate_series(1, {batch}) AS g"
            )
            if (b + 1) % 10 == 0:
                log(f"  preload {gen}: {(b + 1) * batch:,} rows ({time.perf_counter() - t0:.0f} s)")
        load_s = time.perf_counter() - t0
        conn.execute("VACUUM ANALYZE k5_ins")
        conn.execute("CHECKPOINT")
        mx = conn.execute("SELECT id FROM k5_ins ORDER BY id DESC LIMIT 1").fetchone()
        first_client = keys.GENERATORS[gen]()
        older = bool(mx and mx[0] < first_client) if gen in ("uuid7", "tbucket") else None
        sizes = sizes_of(conn)
    mem = mem_delta(mem0, host_mem())
    return {
        "rows": rows,
        "load_s": round(load_s, 1),
        "max_below_client": older,
        "host_mem": mem,
        **sizes,
    }


def sizes_of(conn: psycopg.Connection[Any]) -> dict[str, Any]:
    row = conn.execute(
        "SELECT pg_relation_size('k5_ins_pkey'), pg_relation_size('k5_ins')"
    ).fetchone()
    assert row is not None
    return {"index_bytes": int(row[0]), "heap_bytes": int(row[1])}


def snapshot(conn: psycopg.Connection[Any]) -> dict[str, Any]:
    wal = conn.execute("SELECT wal_records, wal_fpi, wal_bytes FROM pg_stat_wal").fetchone()
    cp = conn.execute(
        "SELECT num_timed, num_requested, num_done FROM pg_stat_checkpointer"
    ).fetchone()
    io = conn.execute(
        "SELECT coalesce(idx_blks_read, 0), coalesce(idx_blks_hit, 0) "
        "FROM pg_statio_user_indexes WHERE indexrelname = 'k5_ins_pkey'"
    ).fetchone()
    ht = conn.execute(
        "SELECT coalesce(heap_blks_read, 0), coalesce(heap_blks_hit, 0) "
        "FROM pg_statio_user_tables WHERE relname = 'k5_ins'"
    ).fetchone()
    lsn = conn.execute(
        "SELECT pg_current_wal_lsn()::text, (pg_current_wal_lsn() - '0/0'::pg_lsn)::bigint, "
        "extract(epoch FROM c.checkpoint_time), (c.redo_lsn - '0/0'::pg_lsn)::bigint "
        "FROM pg_control_checkpoint() c"
    ).fetchone()
    assert wal is not None
    assert cp is not None
    assert io is not None
    assert ht is not None
    assert lsn is not None
    return {
        "t": time.time(),
        "wal_records": int(wal[0]),
        "wal_fpi": int(wal[1]),
        "wal_bytes": int(wal[2]),
        "cp_timed": int(cp[0]),
        "cp_requested": int(cp[1]),
        "cp_done": int(cp[2]),
        "idx_read": int(io[0]),
        "idx_hit": int(io[1]),
        "heap_read": int(ht[0]),
        "heap_hit": int(ht[1]),
        "lsn": lsn[0],
        "lsn_bytes": int(lsn[1]),
        "cp_time": float(lsn[2]),
        "redo": int(lsn[3]),
        **sizes_of(conn),
    }


def insert_worker(
    cfg: dict[str, Any], w: int, n: int, barrier: Any, warmup: float, duration: float
) -> dict[str, Any]:
    conn = common.connect(cfg["port"])
    gen = keys.GENERATORS[cfg["gen"]]
    rng = random.Random(w + 1000 * cfg["rep"])
    k = cfg["rows"]
    values = ", ".join(["(%s, %s, %s, 'PENDING', 10, 1)"] * k)
    sql = f"INSERT INTO k5_ins VALUES {values}"
    rate = cfg.get("rate_per_worker")
    counter, lock, cap = cfg["counter"], cfg["lock"], cfg["cap"]
    lat: list[float] = []
    late: list[float] = []
    per_s: dict[int, int] = {}
    barrier.wait()
    t_start = cfg["start_at"]
    harness.precise_sleep(t_start - time.time())
    p0 = time.perf_counter() - (time.time() - t_start)  # t_start on the perf clock
    next_at = 0.0
    while time.perf_counter() - p0 < duration:
        if rate:
            next_at += rng.expovariate(rate)
            if next_at >= duration:
                break
            harness.precise_sleep(p0 + next_at - time.perf_counter())
            late.append(time.perf_counter() - (p0 + next_at))
        params: list[Any] = []
        for _ in range(k):
            params += [gen(), rng.randrange(100_000), rng.randrange(1000)]
        t0 = time.perf_counter()
        conn.execute(sql, params)  # type: ignore[arg-type]
        t1 = time.perf_counter()
        lat.append(t1 - t0)
        sec = int(t1 - p0)
        per_s[sec] = per_s.get(sec, 0) + k
        if cap:
            with lock:
                counter.value += k
                reached = counter.value >= cap
            if reached:
                break
    conn.close()
    return {"lat": lat, "late": late, "per_s": per_s, "stopped_at": time.perf_counter() - p0}


class Sampler:
    """pg_stat_wal and pg_control_checkpoint() every 2 s while a phase runs."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.samples: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        with common.connect(self.port, app="k5mon") as conn:
            while True:
                row = conn.execute(
                    "SELECT w.wal_bytes, w.wal_fpi, w.wal_records, "
                    "extract(epoch FROM c.checkpoint_time), (c.redo_lsn - '0/0'::pg_lsn)::bigint "
                    "FROM pg_stat_wal w, pg_control_checkpoint() c"
                ).fetchone()
                assert row is not None
                self.samples.append(
                    {
                        "t": time.time(),
                        "wal_bytes": int(row[0]),
                        "wal_fpi": int(row[1]),
                        "wal_records": int(row[2]),
                        "cp_time": float(row[3]),
                        "redo": int(row[4]),
                    }
                )
                if self._stop.wait(2):
                    return

    def __enter__(self) -> Sampler:
        self._t.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._t.join()


def walinspect(conn: psycopg.Connection[Any], start_b: int, end: str, end_b: int) -> dict[str, Any]:
    """FPI bytes and split records over the part of the phase's WAL still on disk."""
    oldest = conn.execute(
        "SELECT min(name) FROM pg_ls_waldir() WHERE name ~ '^[0-9A-F]{24}$'"
    ).fetchone()
    assert oldest is not None
    assert oldest[0]
    name = oldest[0]
    seg_b = int(name[8:16], 16) * 2**32 + int(name[16:24], 16) * 16 * 2**20
    from_b = max(start_b, seg_b + 16 * 2**20)  # skip the oldest segment: it may be recycled now
    if from_b >= end_b:
        return {"coverage": 0.0}
    from_lsn = f"{from_b >> 32:X}/{from_b & 0xFFFFFFFF:X}"
    t0 = time.perf_counter()
    try:
        rows = conn.execute(
            'SELECT "resource_manager/record_type", count, record_size, fpi_size '
            "FROM pg_get_wal_stats(%s::pg_lsn, %s::pg_lsn, per_record => true)",
            (from_lsn, end),
        ).fetchall()
    except psycopg.Error as exc:
        return {"coverage": 0.0, "error": str(exc)}
    rec_b = sum(int(r[2]) for r in rows)
    fpi_b = sum(int(r[3]) for r in rows)
    by_type = {
        r[0]: {"count": int(r[1]), "record_size": int(r[2]), "fpi_size": int(r[3])}
        for r in rows
        if int(r[1]) > 0
    }
    return {
        "coverage": round((end_b - from_b) / max(1, end_b - start_b), 4),
        "from_lsn": from_lsn,
        "seconds": round(time.perf_counter() - t0, 1),
        "record_bytes": rec_b,
        "fpi_bytes": fpi_b,
        "fpi_share": fpi_b / max(1, rec_b + fpi_b),
        "splits": sum(v["count"] for k, v in by_type.items() if k.startswith("Btree/SPLIT")),
        "by_type": by_type,
    }


def cycles(
    samples: list[dict[str, Any]], per_s: dict[int, int], t0: float, pre: dict[str, Any]
) -> dict[str, Any]:
    """WAL and inserts over whole checkpoint cycles: from the phase's own CHECKPOINT to the last
    checkpoint start (redo LSN, start time) seen completed while the phase ran."""
    first = (pre["cp_time"], pre["redo"])
    starts = sorted({first} | {(s["cp_time"], s["redo"]) for s in samples if s["redo"] > first[1]})
    rel = [round(a - t0, 1) for a, _ in starts]
    if len(starts) < 2:
        return {"cycles": 0, "checkpoint_starts": rel}
    (ta, ra), (tb, rb) = starts[0], starts[-1]
    ins = sum(c for s, c in per_s.items() if ta - t0 <= s < tb - t0)
    return {
        "cycles": len(starts) - 1,
        "checkpoint_starts": rel,
        "span_s": round(tb - ta, 1),
        "inserts": ins,
        "wal_bytes": rb - ra,
        "wal_bytes_per_insert": (rb - ra) / ins if ins else None,
        "inserts_per_s": ins / (tb - ta) if tb > ta else None,
    }


def host_mem() -> dict[str, Any]:
    """Host memory state (2026-11-30 change record): swap in use, cumulative swap-ins/outs
    (16 KiB pages), the free share macOS reports, and the Docker VM process's resident size."""
    import re
    import subprocess

    def sh(*cmd: str) -> str:
        return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout

    swap = re.search(r"used = ([0-9.]+)M", sh("sysctl", "-n", "vm.swapusage"))
    vs = sh("vm_stat")
    sin = re.search(r"Swapins:\s+(\d+)", vs)
    sout = re.search(r"Swapouts:\s+(\d+)", vs)
    free = re.search(r"free percentage: (\d+)%", sh("memory_pressure"))
    rss = 0
    for line in sh("ps", "-Ao", "rss=,comm=").splitlines():
        if "Virtualization.VirtualMachine" in line:
            rss += int(line.split()[0])
    return {
        "swap_used_mb": float(swap.group(1)) if swap else None,
        "swapins": int(sin.group(1)) if sin else None,
        "swapouts": int(sout.group(1)) if sout else None,
        "free_pct": int(free.group(1)) if free else None,
        "vm_rss_mb": round(rss / 1024),
    }


def mem_delta(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"before": a, "after": b}
    for k in ("swapins", "swapouts"):
        if a.get(k) is not None and b.get(k) is not None:
            out[f"{k}_delta"] = b[k] - a[k]
    return out


def run_phase(
    port: int, gen: str, size: str, rep: int, phase: str, duration: float, rows0: int
) -> dict[str, Any]:
    workers, rows = PHASES[phase]
    ctx = mp.get_context("spawn")
    before_q = harness.wait_quiet()
    with common.connect(port) as conn:
        conn.execute("CHECKPOINT")
        pre = snapshot(conn)
    cap = int(GROWTH_CAP[size] * rows0) if phase == "k100" else 0
    cfg = {
        "port": port,
        "gen": gen,
        "rep": rep,
        "rows": rows,
        "start_at": time.time() + 6,
        "rate_per_worker": RATE / workers if phase == "r1000" else None,
        "counter": ctx.Value("q", 0, lock=False),
        "lock": ctx.Lock(),
        "cap": cap,
    }
    mem0 = host_mem()
    with harness.HostMonitor(port) as mon, Sampler(port) as samp:
        parts = harness.run_workers(insert_worker, cfg, workers, warmup=0, duration=duration)
    mem1 = host_mem()
    time.sleep(1.0)  # let the backends' statistics reach the shared stats
    with common.connect(port) as conn:
        post = snapshot(conn)
        wi = walinspect(conn, pre["lsn_bytes"], post["lsn"], post["lsn_bytes"])
    during = mon.summary()
    inserts = sum(sum(p["per_s"].values()) for p in parts)
    span = max(min(duration, max(p["stopped_at"] for p in parts)), 1.0)
    lat = [x for p in parts for x in p["lat"]]
    late = [x for p in parts for x in p["late"]]
    per_s: dict[int, int] = {}
    for p in parts:
        for s, c in p["per_s"].items():
            per_s[int(s)] = per_s.get(int(s), 0) + c
    win = [
        sum(per_s.get(s, 0) for s in range(i, i + WINDOW_S)) / WINDOW_S
        for i in range(0, int(span) - WINDOW_S + 1, WINDOW_S)
    ]
    d = {
        k: post[k] - pre[k]
        for k in pre
        if isinstance(pre[k], int) and k not in ("lsn_bytes", "redo")
    }
    wal_b = d["wal_bytes"]
    fpi_share = wi.get("fpi_share")
    return {
        "gen": gen,
        "size": size,
        "rep": rep,
        "phase": phase,
        "workers": workers,
        "rows_per_txn": rows,
        "duration_s": duration,
        "span_s": round(span, 1),
        "growth_cap_rows": cap,
        "rows_at_start": rows0,
        "host_mem": mem_delta(mem0, mem1),
        "inserts": inserts,
        "inserts_per_s": inserts / span,
        "window_inserts_per_s": win,
        "wal_bytes_per_insert": wal_b / inserts,
        "wal_records_per_insert": d["wal_records"] / inserts,
        "fpi_per_insert": d["wal_fpi"] / inserts,
        "wal_bytes_per_insert_without_fpi": (
            wal_b * (1 - fpi_share) / inserts if fpi_share is not None else None
        ),
        "fpi_bytes_per_insert": wal_b * fpi_share / inserts if fpi_share is not None else None,
        "splits": d["index_bytes"] // 8192,
        "splits_per_1k_inserts": 1000 * (d["index_bytes"] // 8192) / inserts,
        "whole_cycles": cycles(samp.samples, per_s, cfg["start_at"], pre),
        "delta": d,
        "pre": pre,
        "post": post,
        "walinspect": wi,
        "lat_p50_ms": round(1000 * common.percentile(lat, 50), 3),
        "lat_p99_ms": round(1000 * common.percentile(lat, 99), 3),
        "late_p99_ms": round(1000 * common.percentile(late, 99), 3) if late else None,
        "host_before": before_q,
        "host_during": during,
        "free_gib": round(free_gib(), 1),
    }


def done() -> set[tuple[str, str, int, str]]:
    return {(r["gen"], r["size"], r["rep"], r["phase"]) for r in common.read_jsonl("m6.jsonl")}


def loads(reps_1x: int, gens: list[str], sizes: list[str]) -> list[tuple[str, str, int, list[str]]]:
    """(gen, size, rep, phases on this load), in the order of the Method."""
    out: list[tuple[str, str, int, list[str]]] = []
    if "1x" in sizes:
        for r in range(1, reps_1x + 1):
            for g in gens:
                out += [(g, "1x", r, ["r1000", "k1"]), (g, "1x", r, ["k100"])]
    if "10x" in sizes:
        out += [(g, "10x", 1, ["r1000", "k1", "k100"]) for g in gens]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--duration", type=float, default=600)
    ap.add_argument("--reps-1x", type=int, default=2)
    ap.add_argument("--gens", nargs="*", default=["uuid7", "uuid4"])
    ap.add_argument("--sizes", nargs="*", default=["1x", "10x"])
    ap.add_argument("--phases", nargs="*", default=list(PHASES))
    ap.add_argument("--rows", type=int, help="override the preload size (smoke tests only)")
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    log(f"# insert_cost.py (M6) {datetime.now(UTC).isoformat()} {vars(a)}")
    finished = done() if a.resume else set()
    with common.connect(a.port) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_walinspect")
        log(f"settings: {common.settings(conn)}")
    for gen, size, rep, phases in loads(a.reps_1x, a.gens, a.sizes):
        todo = [ph for ph in phases if ph in a.phases and (gen, size, rep, ph) not in finished]
        if not todo:
            continue
        if free_gib() < MIN_FREE_GIB:
            raise RuntimeError(f"host free space {free_gib():.1f} GiB < {MIN_FREE_GIB} GiB: stop")
        rows = a.rows or ROWS[size]
        log(f"== {gen} {size} rep {rep} {todo}: preload {rows:,} rows (free {free_gib():.1f} GiB)")
        pre = preload(a.port, gen, rows)
        log(f"   preloaded: {pre}")
        current = rows
        for ph in todo:
            for run_try in range(1, 6):
                rec = run_phase(a.port, gen, size, rep, ph, a.duration, current)
                rec["preload"] = pre
                rec["run_try"] = run_try
                current += rec["inserts"]
                if rec["host_during"]["quiet"]:
                    break
                common.write_jsonl("m6_discarded.jsonl", [rec])
                log(f"# discarded (host not quiet): {rec['host_during']}")
                if size == "1x":
                    pre = preload(a.port, gen, rows)
                    current = rows
            else:
                raise RuntimeError("no quiet phase in 5 tries")
            common.write_jsonl("m6.jsonl", [rec])
            wc = rec["whole_cycles"]
            nofpi = rec["wal_bytes_per_insert_without_fpi"]
            log(
                f"   {gen} {size} rep {rep} {ph}: {rec['inserts_per_s']:.0f} ins/s, "
                f"WAL {rec['wal_bytes_per_insert']:.0f} B/ins "
                f"(no-FPI {nofpi if nofpi is None else round(nofpi)}), "
                f"FPI {rec['fpi_per_insert']:.4f}/ins, "
                f"splits/1k {rec['splits_per_1k_inserts']:.2f}, "
                f"cp {rec['delta']['cp_timed']}t/{rec['delta']['cp_requested']}r/"
                f"{rec['delta']['cp_done']}d, cycles {wc.get('cycles')} "
                f"({wc.get('wal_bytes_per_insert')} B/ins), "
                f"idx {rec['post']['index_bytes'] / 2**20:.0f} MiB, "
                f"walinspect cov {rec['walinspect'].get('coverage')}, "
                f"lat p50/p99 {rec['lat_p50_ms']}/{rec['lat_p99_ms']} ms, "
                f"host {rec['host_during']['mean_external_pct']}, "
                f"swapins {rec['host_mem'].get('swapins_delta')}, "
                f"swap {rec['host_mem']['after']['swap_used_mb']} MB, "
                f"vm rss {rec['host_mem']['after']['vm_rss_mb']} MB"
            )
    with common.connect(a.port) as conn:
        conn.execute("DROP TABLE IF EXISTS k5_ins")
    log("done")


if __name__ == "__main__":
    main()
