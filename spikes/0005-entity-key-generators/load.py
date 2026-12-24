"""Load harness of spike 0005 (durable profile, port 26433).

  fk      M2  create parent + 3 children, engine / perstmt shape, workers 8/32/64
  window  M3  spike 0003 C3 with the row read aged by N global inserts
  lti     M4  alternating create / add-child (load parent + children, insert a child)
  open    M5  the three workloads in an open loop at 10 / 100 / 1,000 commands per second

uv run python spikes/0005-entity-key-generators/load.py <mode> --port 26433 [--resume]
Raw per-run records go to results/m<k>.jsonl.
"""

from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import random
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import common
import harness
import keys
import psycopg
from harness import Stmt

ISO: Stmt = ("BEGIN ISOLATION LEVEL SERIALIZABLE", ())
TIMEOUT: Stmt = ("SET LOCAL statement_timeout = '2s'", ())
CLAIM = "INSERT INTO k5_run_claim(id) VALUES (%s)"
OUTBOX: Stmt = ("INSERT INTO k5_outbox(payload) VALUES ('{\"e\": 1}')", ())
XACT: Stmt = ("SELECT pg_current_xact_id()::text", ())
COMMIT: Stmt = ("COMMIT", ())
LSN: Stmt = ("SELECT pg_current_wal_insert_lsn()::text", ())

INS_P = "INSERT INTO k5_parent(id) VALUES (%s)"
INS_C = "INSERT INTO k5_child(id, parent_id, qty) VALUES (%s, %s, 1)"
SEL_P = "SELECT * FROM k5_parent WHERE id = %s"
SEL_C = "SELECT * FROM k5_child WHERE parent_id = %s ORDER BY id"
BUMP = "UPDATE k5_parent SET version = version + 1 WHERE id = %s AND version = %s"
SEL_O = "SELECT * FROM k5_orders WHERE id = %s"
INS_O = "INSERT INTO k5_orders VALUES (%s, 1, 1, 'PENDING', 10, 1)"
RI_QUERY = "SELECT 1 FROM ONLY k5_parent x WHERE id = $1 FOR KEY SHARE OF x"

PRELOAD = 100_000
CHILDREN = 3
RING = 8192

COMMON_DDL = """
DROP TABLE IF EXISTS k5_child, k5_parent, k5_orders, k5_run_claim, k5_outbox;
CREATE TABLE k5_run_claim (id uuid PRIMARY KEY);
CREATE TABLE k5_outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
    payload jsonb NOT NULL
);
CREATE INDEX k5_outbox_xid ON k5_outbox (xid);
"""
FK_DDL = """
CREATE TABLE k5_parent (id uuid PRIMARY KEY, version int NOT NULL DEFAULT 1, note text);
CREATE TABLE k5_child (
    id uuid PRIMARY KEY,
    parent_id uuid NOT NULL REFERENCES k5_parent (id),
    qty int NOT NULL
);
CREATE INDEX k5_child_parent ON k5_child (parent_id);
"""
ORDERS_DDL = """
CREATE TABLE k5_orders (
    id uuid PRIMARY KEY,
    user_id bigint NOT NULL,
    store_id int NOT NULL,
    status text NOT NULL,
    total numeric NOT NULL,
    version int NOT NULL
) WITH (fillfactor = 70);
CREATE INDEX k5_orders_user ON k5_orders (user_id, id);
"""


# ----------------------------------------------------------------------------- preparation


def prepare_fk(port: int, key: str, *, checkpoint: bool = True) -> dict[str, Any]:
    """Recreate the FK schema, preload parents with their children (indexes in place),
    VACUUM ANALYZE, CHECKPOINT; returns the parent keys in insert order and the plan check."""
    ks = keys.preload_keys(key, PRELOAD, per=1 + CHILDREN)
    parents = ks[:: 1 + CHILDREN]
    with common.connect(port) as conn:
        conn.execute(COMMON_DDL + FK_DDL)  # type: ignore[arg-type]
        common.copy_rows(conn, "k5_parent", "id", ((p,) for p in parents))
        common.copy_rows(
            conn,
            "k5_child",
            "id, parent_id, qty",
            (
                (ks[i + j], ks[i], 1)
                for i in range(0, len(ks), 1 + CHILDREN)
                for j in range(1, 1 + CHILDREN)
            ),
        )
        conn.execute("VACUUM ANALYZE k5_parent, k5_child")
        if checkpoint:
            conn.execute("CHECKPOINT")
        plan = fk_plan_check(conn, parents[-1], key)
    return {"parents": parents, "plan": plan}


def fk_plan_check(conn: psycopg.Connection[Any], newest: uuid.UUID, key: str) -> dict[str, Any]:
    """The RI query's generic plan and the SIRead locks of a child INSERT of the newest parent."""
    plan = [r[0] for r in conn.execute(f"EXPLAIN (GENERIC_PLAN) {RI_QUERY}").fetchall()]  # type: ignore[arg-type]
    conn.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
    conn.execute(INS_C, (keys.GENERATORS[key](), newest))
    locks = conn.execute(
        """SELECT l.locktype, c.relname, l.page, l.tuple FROM pg_locks l
           LEFT JOIN pg_class c ON c.oid = l.relation
           WHERE l.mode = 'SIReadLock' AND l.pid = pg_backend_pid()
           ORDER BY 1, 2, 3, 4"""
    ).fetchall()
    conn.execute("ROLLBACK")
    pages = conn.execute(
        "SELECT relpages, reltuples FROM pg_class WHERE relname = 'k5_parent_pkey'"
    ).fetchone()
    index_scan = any("Index Scan using k5_parent_pkey" in line for line in plan)
    return {
        "plan": plan,
        "index_scan": index_scan,
        "siread": [list(r) for r in locks],
        "pkey_relpages": pages and pages[0],
    }


def prepare_window(port: int, key: str) -> list[uuid.UUID]:
    ks = keys.preload_keys(key, PRELOAD)
    with common.connect(port) as conn:
        conn.execute(COMMON_DDL + ORDERS_DDL)  # type: ignore[arg-type]
        common.copy_rows(
            conn,
            "k5_orders",
            "id, user_id, store_id, status, total, version",
            ((k, 1, 1, "PENDING", 10, 1) for k in ks),
        )
        conn.execute("VACUUM ANALYZE k5_orders")
        conn.execute("CHECKPOINT")
    return ks


def leaf_stats(conn: psycopg.Connection[Any], index: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT count(*),
                  percentile_cont(0.5) WITHIN GROUP (ORDER BY live_items),
                  min(live_items), max(live_items),
                  max(live_items) FILTER (WHERE btpo_next = 0)
           FROM bt_multi_page_stats(%s, 1, -1) WHERE type = 'l'""",
        (index,),
    ).fetchone()
    assert row is not None
    return {
        "leaves": row[0],
        "median_live_items": row[1],
        "min_live_items": row[2],
        "max_live_items": row[3],
        "rightmost_live_items": row[4],
    }


def hot_stats(conn: psycopg.Connection[Any]) -> dict[str, tuple[int, int]]:
    rows = conn.execute(
        "SELECT relname, n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables "
        "WHERE relname LIKE 'k5_%%' AND n_tup_upd > 0"
    ).fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


# ----------------------------------------------------------------------------- commands


class Commands:
    """The attempt functions of one worker process. Keys are generated per attempt."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.gen = keys.GENERATORS[cfg["key"]]
        self.gap = float(cfg.get("gap", 0)) / 1000  # M5: seconds between round trip 1 and 2
        self.rid = uuid.uuid7()
        self.created: uuid.UUID | None = None  # parent of the last successful create attempt
        self.inserted: uuid.UUID | None = None  # order of the last successful window attempt
        self.target: uuid.UUID | None = None  # add-child parent / window row read
        self.bump_misses = 0
        self.measuring = False
        self.txn_s = 0.0  # summed BEGIN-to-end time of measured attempts (in-flight count)
        self.ages: list[int] = []  # add-child target ages (publications since it was published)

    def new_command(self, measuring: bool) -> None:
        self.rid = uuid.uuid7()  # one run ID per command, reused by its retries
        self.created = None
        self.inserted = None
        self.measuring = measuring

    def _timed(self, t0: float) -> None:
        if self.measuring:
            self.txn_s += time.perf_counter() - t0

    def _gap(self) -> None:
        if self.gap:
            harness.precise_sleep(self.gap)

    def create(self, c: psycopg.Connection[Any], _a: int) -> None:
        t0 = time.perf_counter()
        try:
            pid = self.gen()
            writes: list[Stmt] = [(INS_P, (pid,))]
            writes += [(INS_C, (self.gen(), pid)) for _ in range(CHILDREN)]
            tail = [OUTBOX, XACT, COMMIT, LSN]
            if self.cfg.get("shape", "engine") == "perstmt":
                harness.sequential(c, [ISO, TIMEOUT, (CLAIM, (self.rid,)), *writes, *tail])
            else:
                harness.round_trip(c, [ISO, TIMEOUT, (CLAIM, (self.rid,))])
                self._gap()
                harness.round_trip(c, [*writes, *tail])
            self.created = pid
        finally:
            self._timed(t0)

    def add_child(self, c: psycopg.Connection[Any], _a: int) -> None:
        t0 = time.perf_counter()
        try:
            p = self.target
            assert p is not None
            res = harness.round_trip(
                c, [ISO, TIMEOUT, (CLAIM, (self.rid,)), (SEL_P, (p,)), (SEL_C, (p,))]
            )
            prow = res[3]
            if not prow:
                raise harness.Dropped("parent not found")
            version = prow[0][1]
            writes: list[Stmt] = [(INS_C, (self.gen(), p))]
            bump = self.cfg.get("bump", "bump") == "bump"
            if bump:
                writes.append((BUMP, (p, version)))
            self._gap()
            out = harness.round_trip(c, [*writes, OUTBOX, XACT, COMMIT, LSN])
            if bump and out[1] != 1:
                self.bump_misses += 1
        finally:
            self._timed(t0)

    def window(self, c: psycopg.Connection[Any], _a: int) -> None:
        t0 = time.perf_counter()
        try:
            new = self.gen()
            harness.round_trip(c, [ISO, TIMEOUT, (CLAIM, (self.rid,)), (SEL_O, (self.target,))])
            self._gap()
            harness.round_trip(c, [(INS_O, (new,)), OUTBOX, XACT, COMMIT, LSN])
            self.inserted = new
        finally:
            self._timed(t0)


def _iso_check(conn: psycopg.Connection[Any]) -> str:
    conn.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
    row = conn.execute("SELECT current_setting('transaction_isolation')").fetchone()
    conn.execute("ROLLBACK")
    return str(row and row[0])


KINDS = ("create", "add_child", "window")


def do_command(
    conn: psycopg.Connection[Any],
    cmds: Commands,
    stats: dict[str, harness.Stats],
    rng: random.Random,
    kind: str,
    record: bool,
    cfg: dict[str, Any],
    read_target: uuid.UUID | None = None,
) -> bool:
    """One command of the given kind with retries (design 8.3); publishes what it committed."""
    ring: harness.Ring | None = cfg.get("ring")
    pring: harness.Ring | None = cfg.get("pring")
    if kind == "add_child":
        assert pring is not None
        took = pring.take_newest()
        if took is None:
            # no untaken parent (creates that ended in RetryExhausted published none): this
            # slot runs a create instead, counted (change record, 2026-11-26 16:45)
            if record:
                stats["add_child"].extra["no_parent_ran_create"] = (
                    stats["add_child"].extra.get("no_parent_ran_create", 0) + 1
                )
            kind = "create"
        else:
            cmds.target, age = took
            if record:
                cmds.ages.append(age)
    cmds.new_command(record)
    if kind == "create":
        ok = harness.run_command(conn, cmds.create, stats[kind], rng, max_attempts=4, record=record)
        if ok and pring is not None and cmds.created is not None:
            pring.publish(cmds.created)
        return ok
    if kind == "add_child":
        return harness.run_command(
            conn, cmds.add_child, stats[kind], rng, max_attempts=4, record=record
        )
    assert ring is not None
    cmds.target = read_target
    ok = harness.run_command(conn, cmds.window, stats[kind], rng, max_attempts=4, record=record)
    if ok and cmds.inserted is not None:
        ring.publish(cmds.inserted)
    return ok


def _out(cmds: Commands, stats: dict[str, harness.Stats], iso: str) -> dict[str, Any]:
    out: dict[str, Any] = {k: v.to_dict() for k, v in stats.items() if v.attempts or v.commands}
    out["iso"] = iso
    out["bump_misses"] = cmds.bump_misses
    out["txn_s"] = cmds.txn_s
    out["ages"] = cmds.ages
    return out


# ----------------------------------------------------------------------------- closed loop


def closed_worker(
    cfg: dict[str, Any], w: int, n: int, barrier: Any, warmup: float, duration: float
) -> dict[str, Any]:
    """M2 (fk), M3 (window), M4 (lti): back-to-back commands, retries per design 8.3."""
    conn = common.connect(cfg["port"])
    rng = random.Random(5000 + w + 7919 * cfg["rep"])
    cmds = Commands(cfg)
    stats = {k: harness.Stats() for k in KINDS}
    iso = _iso_check(conn)
    ring: harness.Ring | None = cfg.get("ring")
    own: uuid.UUID | None = None
    mode = cfg["mode"]
    if mode == "window" and cfg["n"] == "own":
        own = cmds.gen()
        conn.execute(INS_O, (own,))
    barrier.wait()
    _, measure_from, deadline = harness.window(cfg, warmup, duration)
    i = 0
    while (now := time.perf_counter()) < deadline:
        record = now >= measure_from
        if mode == "fk" or (mode == "lti" and i % 2 == 0):
            do_command(conn, cmds, stats, rng, "create", record, cfg)
        elif mode == "lti":
            do_command(conn, cmds, stats, rng, "add_child", record, cfg)
        else:
            assert ring is not None
            target = own if cfg["n"] == "own" else ring.aged(int(cfg["n"]))
            ok = do_command(conn, cmds, stats, rng, "window", record, cfg, target)
            if ok and cfg["n"] == "own":
                own = cmds.inserted
        i += 1
    conn.close()
    return _out(cmds, stats, iso)


# ----------------------------------------------------------------------------- open loop

COOLDOWN = 10.0


def schedule(rate: float, total: float, seed: int) -> list[float]:
    rng = random.Random(seed)
    t, out = 0.0, []
    while True:
        t += rng.expovariate(rate)
        if t >= total:
            return out
        out.append(t)


def open_worker(
    cfg: dict[str, Any], w: int, n: int, barrier: Any, warmup: float, duration: float
) -> dict[str, Any]:
    """M5: arrivals at scheduled times (Poisson, seed per run index), taken in order from a shared
    counter by a pool of processes; a command starts late only when every process is busy.
    Arrivals continue through a cool-down that is not counted; every window command finishes."""
    conn = common.connect(cfg["port"])
    rng = random.Random(9000 + w + 7919 * cfg["rep"])
    cmds = Commands(cfg)
    stats = {k: harness.Stats() for k in KINDS}
    iso = _iso_check(conn)
    ring: harness.Ring | None = cfg.get("ring")
    nxt, inflight, maxin, lock = cfg["next"], cfg["inflight"], cfg["max_inflight"], cfg["lock"]
    sched = schedule(cfg["rate"], warmup + duration + COOLDOWN, cfg["seed"])
    workload = cfg["workload"]
    lateness: dict[str, list[float]] = {k: [] for k in KINDS}
    latency: dict[str, list[float]] = {k: [] for k in KINDS}
    last_done = 0.0
    shed = 0
    barrier.wait()
    # t = 0 of the schedule on the perf clock; align_at (unix time) is the start of the window
    t0 = time.perf_counter() + (cfg["align_at"] - time.time()) - warmup
    while True:
        with lock:
            i = nxt.value
            nxt.value = i + 1
        if i >= len(sched):
            break
        at = t0 + sched[i]
        harness.precise_sleep(at - time.perf_counter())
        start = time.perf_counter()
        late = start - at
        measured = warmup <= sched[i] < warmup + duration
        if late > 30.0:  # hopelessly behind: shed instead of running (counted)
            shed += measured
            continue
        with lock:
            inflight.value += 1
            maxin.value = max(maxin.value, inflight.value)
        if workload == "fk" or (workload == "lti" and i % 2 == 0):
            kind = "create"
        elif workload == "lti":
            kind = "add_child"
        else:
            kind = "window"
        target = ring.aged(0) if kind == "window" and ring is not None else None
        do_command(conn, cmds, stats, rng, kind, measured, cfg, target)
        end = time.perf_counter()
        with lock:
            inflight.value -= 1
        if measured:
            lateness[kind].append(late)
            latency[kind].append(end - at)
            last_done = max(last_done, end - t0 - warmup)
    conn.close()
    out = _out(cmds, stats, iso)
    for k in KINDS:
        if k in out:
            out[k]["lateness"] = lateness[k]
            out[k]["latency_sched"] = latency[k]
    out["last_done"] = last_done
    out["shed"] = shed
    return out


# ----------------------------------------------------------------------------- orchestration


def merge_kind(parts: list[dict[str, Any]], kind: str) -> dict[str, Any] | None:
    ps = [p[kind] for p in parts if kind in p]
    if not ps:
        return None
    m = harness.merge(ps)
    lat = m.pop("latencies")
    m["latency_p50_ms"] = round(1000 * common.percentile(lat, 50), 2) if lat else None
    m["latency_p99_ms"] = round(1000 * common.percentile(lat, 99), 2) if lat else None
    if "lateness" in ps[0]:
        late = [x for p in ps for x in p["lateness"]]
        ls = [x for p in ps for x in p["latency_sched"]]
        m["lateness_p50_ms"] = round(1000 * common.percentile(late, 50), 2) if late else None
        m["lateness_p99_ms"] = round(1000 * common.percentile(late, 99), 2) if late else None
        m["lateness_max_ms"] = round(1000 * max(late), 2) if late else None
        m["late_starts_gt10ms"] = sum(1 for x in late if x > 0.010)
        m["sched_latency_p50_ms"] = round(1000 * common.percentile(ls, 50), 2) if ls else None
        m["sched_latency_p99_ms"] = round(1000 * common.percentile(ls, 99), 2) if ls else None
    e = m["errors"].get(common.SERIALIZATION_FAILURE, 0)
    m["rate_40001_per_attempt"] = e / m["attempts"] if m["attempts"] else None
    m["exhausted_share"] = m["exhausted"] / m["commands"] if m["commands"] else None
    return m


def cells(mode: str) -> list[dict[str, Any]]:
    gens = ("uuid7", "uuid4", "tbucket")
    if mode == "fk":
        return [
            {"mode": "fk", "key": k, "shape": s, "workers": w}
            for s in ("engine", "perstmt")
            for w in (8, 32, 64)
            for k in gens
        ]
    if mode == "window":
        grid = {
            "uuid7": ["own", 0, 16, 32, 64, 128, 192, 256, 384, 512, 1024, 4096],
            "uuid4": ["own", 0, 256, 4096],
            "tbucket": [0, 64, 256, 1024, 4096],
        }
        return [
            {"mode": "window", "key": k, "n": str(n), "workers": 32} for k in gens for n in grid[k]
        ]
    if mode == "lti":
        out = [
            {"mode": "lti", "key": k, "bump": "bump", "workers": w}
            for w in (8, 32, 64)
            for k in gens
        ]
        out += [{"mode": "lti", "key": k, "bump": "nobump", "workers": 32} for k in gens]
        return out
    if mode == "open":
        out = []
        for wl in ("fk", "window", "lti"):
            for r in (10, 100, 1000):
                out += [{"mode": "open", "workload": wl, "key": k, "rate": r} for k in gens]
                if (
                    r == 100
                ):  # the gap d between the round trips (a deployment's network + use case)
                    out += [
                        {"mode": "open", "workload": wl, "key": k, "rate": r, "gap": g}
                        for g in (5, 20)
                        for k in ("uuid7", "uuid4")
                    ]
        return out
    raise ValueError(mode)


CELL_KEYS = ("mode", "key", "shape", "workers", "n", "bump", "workload", "rate", "gap")
OPEN_WINDOW = {10: 180.0, 100: 120.0, 1000: 60.0}
if os.environ.get("SPIKE_SMOKE"):  # smoke tests only: short windows, output discarded
    OPEN_WINDOW = {10: 5.0, 100: 5.0, 1000: 5.0}
OPEN_POOL = 64
OPEN_WARMUP = 5.0


def cell_label(c: dict[str, Any]) -> str:
    return " ".join(f"{k}={c[k]}" for k in CELL_KEYS if k in c)


def run_cell(
    port: int, c: dict[str, Any], rep: int, warmup: float, duration: float
) -> dict[str, Any]:
    ctx = mp.get_context("spawn")
    mode = c["mode"]
    cfg: dict[str, Any] = {"port": port, "rep": rep, **c}
    workload = c.get("workload", mode)
    prep: dict[str, Any] = {}
    if workload in ("fk", "lti"):
        prep = prepare_fk(port, c["key"])
        if workload == "lti":
            cfg["pring"] = harness.Ring(ctx, RING, prep["parents"])
        plan = prep["plan"]
    else:
        seed_keys = prepare_window(port, c["key"])
        cfg["ring"] = harness.Ring(ctx, RING, seed_keys)
        plan = None
    slru0 = slru()
    if mode == "open":
        window_s = OPEN_WINDOW[c["rate"]]
        # tbucket: the window starts on a minute boundary; the others start a few seconds out
        cfg["align_at"] = (
            keys.next_boundary(OPEN_WARMUP + 8)
            if c["key"] == "tbucket"
            else time.time() + OPEN_WARMUP + 8
        )
        cfg["seed"] = 100 * rep + c["rate"]
        cfg["next"] = ctx.Value("q", 0, lock=False)
        cfg["inflight"] = ctx.Value("i", 0, lock=False)
        cfg["max_inflight"] = ctx.Value("i", 0, lock=False)
        cfg["lock"] = ctx.Lock()
        if c["key"] == "tbucket":
            _sleep_until(cfg["align_at"] - OPEN_WARMUP - 8)
        with harness.HostMonitor(port) as mon:
            parts = harness.run_workers(
                open_worker, cfg, OPEN_POOL, warmup=OPEN_WARMUP, duration=window_s
            )
        dur = window_s
        workers = OPEN_POOL
    else:
        dur = 60.0 if c["key"] == "tbucket" else duration
        if c["key"] == "tbucket":
            cfg["align_at"] = keys.next_boundary(10)
            _sleep_until(cfg["align_at"] - 8)
        workers = c["workers"]
        with harness.HostMonitor(port) as mon:
            parts = harness.run_workers(closed_worker, cfg, workers, warmup=warmup, duration=dur)
    during = mon.summary()
    time.sleep(1.0)  # let the backends' statistics reach the shared stats
    extra: dict[str, Any] = {}
    with common.connect(port) as conn:
        extra["hot"] = hot_stats(conn)
        if workload == "window":
            extra["leaf"] = leaf_stats(conn, "k5_orders_pkey")
        if workload in ("fk", "lti"):
            extra["rows"] = conn.execute(
                "SELECT (SELECT count(*) FROM k5_parent), (SELECT count(*) FROM k5_child)"
            ).fetchone()
    rec: dict[str, Any] = {
        **{k: c[k] for k in CELL_KEYS if k in c},
        "rep": rep,
        "workers": workers,
        "duration_s": dur,
        "align_at": cfg.get("align_at"),
        "plan": plan,
        "iso": sorted({p["iso"] for p in parts}),
        "bump_misses": sum(p.get("bump_misses", 0) for p in parts),
        "host_during": during,
        **extra,
    }
    for kind in ("create", "add_child", "window"):
        m = merge_kind(parts, kind)
        if m is not None:
            rec[kind] = m
    slru1 = slru()
    rec["slru_serializable"] = {k: slru1[k] - slru0.get(k, 0) for k in slru1}
    rec["mean_inflight_txn"] = sum(p["txn_s"] for p in parts) / dur
    ages = sorted(a for p in parts for a in p["ages"])
    if ages:
        rec["target_age"] = {
            "median": common.percentile(ages, 50),
            "p90": common.percentile(ages, 90),
            "max": ages[-1],
        }
    if mode == "open":
        rec["max_inflight"] = cfg["max_inflight"].value
        rec["shed"] = sum(p["shed"] for p in parts)
        last = max(p["last_done"] for p in parts)
        n_done = sum(rec[k]["commands"] for k in ("create", "add_child", "window") if k in rec)
        late = sum(
            rec[k]["late_starts_gt10ms"] for k in ("create", "add_child", "window") if k in rec
        )
        rec["achieved_rate"] = n_done / max(dur, last)
        rec["span_s"] = last
        rec["late_share"] = late / n_done if n_done else None
        rec["saturated"] = bool(
            (n_done and late / n_done > 0.01) or rec["max_inflight"] >= OPEN_POOL or rec["shed"]
        )
    return rec


def slru() -> dict[str, int]:
    with common.connect(_PORT[0]) as conn:
        row = conn.execute(
            "SELECT blks_zeroed, blks_hit, blks_read, blks_written, blks_exists, flushes, "
            "truncates FROM pg_stat_slru WHERE name = 'serializable'"
        ).fetchone()
    names = ("zeroed", "hit", "read", "written", "exists", "flushes", "truncates")
    return dict(zip(names, (int(x) for x in row or ()), strict=False))


_PORT = [26433]


def _sleep_until(t: float) -> None:
    if (d := t - time.time()) > 0:
        time.sleep(d)


def done(name: str) -> set[tuple[int, str]]:
    return {(r["rep"], cell_label(r)) for r in common.read_jsonl(name)}


def run(
    mode: str, port: int, reps: int, warmup: float, duration: float, resume: bool, only: str
) -> None:
    name = {"fk": "m2", "window": "m3", "lti": "m4", "open": "m5"}[mode]
    _PORT[0] = port
    finished = done(f"{name}.jsonl") if resume else set()
    with common.connect(port) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS pageinspect")
    for rep in range(1, reps + 1):
        for c in cells(mode):
            if only and only not in cell_label(c):
                continue
            if (rep, cell_label(c)) in finished:
                continue
            for run_try in range(1, 6):
                before = harness.wait_quiet()
                rec = run_cell(port, c, rep, warmup, duration)
                if rec["host_during"]["quiet"]:
                    break
                common.write_jsonl(
                    f"{name}_discarded.jsonl",
                    [{**rec, "run_try": run_try, "host_before": before}],
                )
                print(
                    f"# discarded (host not quiet): {cell_label(c)} {rec['host_during']}",
                    flush=True,
                )
            else:
                raise RuntimeError(f"no quiet run for {c} in 5 tries")
            rec["host_before"] = before
            rec["run_try"] = run_try
            rec["ts"] = datetime.now(UTC).isoformat()
            common.write_jsonl(f"{name}.jsonl", [rec])
            parts = []
            for kind in ("create", "add_child", "window"):
                if kind in rec:
                    m = rec[kind]
                    parts.append(
                        f"{kind}: att={m['attempts']} cmds={m['commands']} "
                        f"40001/att={m['rate_40001_per_attempt']:.4f} exh={m['exhausted']} "
                        f"dropped={m['dropped']}"
                    )
            extra = f" txn_inflight={rec['mean_inflight_txn']:.2f}"
            if mode == "open":
                extra += (
                    f" ach={rec['achieved_rate']:.1f}/s max_inflight={rec['max_inflight']}"
                    f" late={rec['late_share']:.4f} saturated={rec['saturated']}"
                )
            plan_ok = rec["plan"]["index_scan"] if rec.get("plan") else "-"
            leaf = rec.get("leaf", {})
            print(
                f"rep={rep} {cell_label(c):<48} {' | '.join(parts)}{extra} plan_idx={plan_ok} "
                f"leaf={leaf.get('median_live_items', '-')}/{leaf.get('rightmost_live_items', '-')} "
                f"host={rec['host_during']['mean_external_pct']}",
                flush=True,
            )


def cleanup(port: int) -> None:
    """Drop everything this spike created (tables k5_*, the contrib extensions)."""
    with common.connect(port) as conn:
        conn.execute(
            "DROP TABLE IF EXISTS k5_child, k5_parent, k5_orders, k5_run_claim, k5_outbox, k5_ins"
        )
        conn.execute("DROP EXTENSION IF EXISTS pageinspect")
        conn.execute("DROP EXTENSION IF EXISTS pg_walinspect")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["fk", "window", "lti", "open", "cleanup"])
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--reps", type=int)
    ap.add_argument("--duration", type=float, default=15)
    ap.add_argument("--warmup", type=float, default=2)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--only", default="", help="substring of the cell label")
    a = ap.parse_args()
    print(f"# load.py {a.mode} {datetime.now(UTC).isoformat()} {vars(a)}", flush=True)
    if a.mode == "cleanup":
        cleanup(a.port)
        return
    reps = a.reps or (3 if a.mode == "open" else 5)
    run(a.mode, a.port, reps, a.warmup, a.duration, a.resume, a.only)


if __name__ == "__main__":
    main()
