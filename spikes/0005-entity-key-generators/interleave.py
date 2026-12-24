"""M1 of spike 0005: load-then-insert, fixed interleavings (fast profile).

uv run python spikes/0005-entity-key-generators/interleave.py --port 26432
Appends to results/m1.txt and prints the same lines.

Two sessions each run one command in the engine's two round trips (design 4.6):
round trip 1 = BEGIN SERIALIZABLE; SET LOCAL; claim; load the parent [; load its children];
round trip 2 = the writes; outbox; xact id; COMMIT; LSN.
"""

from __future__ import annotations

import argparse
import random
import uuid
from datetime import UTC, datetime
from typing import Any

import common
import harness
import keys
import load
import psycopg
from harness import Stmt

LOG: list[str] = []
UPD_C = "UPDATE k5_child SET qty = qty + 1 WHERE id = %s"


def log(line: str = "") -> None:
    print(line, flush=True)
    LOG.append(line)


def rt1(rid: uuid.UUID, p: uuid.UUID, loads: str) -> list[Stmt]:
    out: list[Stmt] = [load.ISO, load.TIMEOUT, (load.CLAIM, (rid,)), (load.SEL_P, (p,))]
    if loads == "full":
        out.append((load.SEL_C, (p,)))
    return out


def rt2(gen: Any, p: uuid.UUID, res: list[Any] | None, write: str) -> list[Stmt]:
    version = res[3][0][1] if res else 1
    if write == "update-child":
        child = res[4][0][0] if res and len(res) > 4 and res[4] else gen()
        w: list[Stmt] = [(UPD_C, (child,)), (load.BUMP, (p, version))]
    else:
        w = [(load.INS_C, (gen(), p))]
        if write == "insert+bump":
            w.append((load.BUMP, (p, version)))
    return [*w, load.OUTBOX, load.XACT, load.COMMIT, load.LSN]


SIREAD = """SELECT l.pid, l.locktype, c.relname, l.page, l.tuple
            FROM pg_locks l LEFT JOIN pg_class c ON c.oid = l.relation
            WHERE l.mode = 'SIReadLock' AND l.pid = ANY(%s)
            ORDER BY l.pid, c.relname, l.locktype, l.page, l.tuple"""


def siread(obs: psycopg.Connection[Any], pids: dict[int, str]) -> None:
    rows = obs.execute(SIREAD, (list(pids),)).fetchall()  # type: ignore[arg-type]
    log(f"    O: SIReadLock rows ({len(rows)}):")
    for r in rows:
        log(f"         {pids[r[0]]} {r[1]:<8} {r[2]} page={r[3]} tuple={r[4]}")


def page_summary(obs: psycopg.Connection[Any], pids: dict[int, str]) -> str:
    """Per session: the locked pages of the two indexes and the child heap (compact)."""
    rows = obs.execute(SIREAD, (list(pids),)).fetchall()  # type: ignore[arg-type]
    out = []
    for pid, name in pids.items():
        parts = []
        for rel in ("k5_parent_pkey", "k5_child_parent", "k5_child"):
            pages = sorted({r[3] for r in rows if r[0] == pid and r[2] == rel and r[1] == "page"})
            rels = any(r[0] == pid and r[2] == rel and r[1] == "relation" for r in rows)
            parts.append(f"{rel}={'REL' if rels else pages}")
        out.append(f"{name}[{' '.join(parts)}]")
    return " ".join(out)


def rightmost(obs: psycopg.Connection[Any], index: str) -> int | None:
    row = obs.execute(
        "SELECT blkno FROM bt_multi_page_stats(%s, 1, -1) WHERE type = 'l' AND btpo_next = 0",
        (index,),
    ).fetchone()
    return row and row[0]


def hot(port: int) -> tuple[int, int]:
    with common.connect(port) as conn:
        row = conn.execute(
            "SELECT n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables WHERE relname = 'k5_parent'"
        ).fetchone()
    return (int(row[0]), int(row[1])) if row else (0, 0)


class Sess:
    def __init__(self, name: str, port: int) -> None:
        self.name = name
        self.conn = common.connect(port)
        self.pid = self.conn.info.backend_pid
        self.errors: list[str] = []

    def send(self, stmts: list[Stmt]) -> list[Any] | None:
        try:
            return harness.round_trip(self.conn, stmts)
        except harness.StmtError as e:
            d = e.exc.diag
            self.errors.append(f"{e.stmt} | {d.sqlstate} {d.message_primary} | {d.message_detail}")
            harness.rollback(self.conn)
            return None


def make_recent(conn: psycopg.Connection[Any], gen: Any) -> uuid.UUID:
    """A parent with 3 children, committed now (the newest parent)."""
    p = gen()
    conn.execute("BEGIN")
    conn.execute(load.INS_P, (p,))
    for _ in range(load.CHILDREN):
        conn.execute(load.INS_C, (gen(), p))
    conn.execute("COMMIT")
    return p


def make_recents(port: int, gen: Any, samepage: bool) -> list[uuid.UUID]:
    """Two recent parents. samepage: both created on one connection, one after the other, so
    their children land on the same heap page (the backend keeps its target block); otherwise
    on two connections, where the free-space map may hand each its own page."""
    if samepage:
        with common.connect(port) as conn:
            return [make_recent(conn, gen), make_recent(conn, gen)]
    out = []
    for _ in range(2):
        with common.connect(port) as conn:
            out.append(make_recent(conn, gen))
    return out


def run_cell(
    port: int,
    key: str,
    target: str,
    write: str,
    loads: str,
    order: str,
    parents: list[uuid.UUID],
    reps: int,
) -> None:
    gen = keys.GENERATORS[key]
    rng = random.Random(f"{key}{target}{write}{loads}{order}")
    label = f"key={key} target={target} write={write} load={loads} order={order}"
    fails = 0
    hot0 = hot(port)
    log(f"-- M1 {label}")
    for rep in range(1, reps + 1):
        if target.startswith("recent"):
            ps = make_recents(port, gen, target == "recent-samepage")
        else:
            ps = rng.sample(parents[: len(parents) * 9 // 10], 2)
        s1, s2 = Sess("S1", port), Sess("S2", port)
        obs = common.connect(port)
        pids = {s1.pid: "S1", s2.pid: "S2"}
        first = rep == 1 and order == "phased"
        pages = ""
        try:
            if rep == 1:
                for p, who in ((ps[0], "S1"), (ps[1], "S2")):
                    plan_p = [r[0] for r in obs.execute(f"EXPLAIN {load.SEL_P}", (p,))]  # type: ignore[arg-type]
                    plan_c = [r[0] for r in obs.execute(f"EXPLAIN {load.SEL_C}", (p,))]  # type: ignore[arg-type]
                    log(f"    plan {who}: parent {plan_p[0].strip()} | children {plan_c}")
                log(
                    f"    rightmost leaves: k5_parent_pkey={rightmost(obs, 'k5_parent_pkey')} "
                    f"k5_child_parent={rightmost(obs, 'k5_child_parent')}"
                )
            r = uuid.uuid7(), uuid.uuid7()
            if order == "phased":
                a = s1.send(rt1(r[0], ps[0], loads))
                b = s2.send(rt1(r[1], ps[1], loads))
                pages = page_summary(obs, pids)
                if first:
                    log("    [after both loads]")
                    siread(obs, pids)
                s1.send(rt2(gen, ps[0], a, write))
                if first:
                    log("    [after S1's write batch (S1 committed), before S2's]")
                    siread(obs, pids)
                s2.send(rt2(gen, ps[1], b, write))
            else:
                a = s1.send(rt1(r[0], ps[0], loads))
                s1.send(rt2(gen, ps[0], a, write))
                b = s2.send(rt1(r[1], ps[1], loads))
                s2.send(rt2(gen, ps[1], b, write))
        finally:
            for s in (s1, s2):
                s.conn.close()
            obs.close()
        failed = bool(s1.errors or s2.errors)
        fails += failed
        outcome = "; ".join(
            f"{s.name}: {'ok' if not s.errors else ' / '.join(s.errors)}" for s in (s1, s2)
        )
        log(f"    rep {rep}: {outcome}" + (f" | locks after loads: {pages}" if pages else ""))
    hot1 = hot(port)
    log(
        f"  => {label}: {fails}/{reps} failed; k5_parent updates {hot1[0] - hot0[0]}, "
        f"HOT {hot1[1] - hot0[1]}"
    )


def cells(key: str) -> list[tuple[str, str, str]]:
    """(target, write, load) per key."""
    writes = ("insert+bump", "insert", "update-child")
    out = [("recent", w, "full") for w in writes]
    if key == "uuid7":
        out += [("old", w, "full") for w in writes]
        out.append(("recent", "insert", "parent-only"))
    # added after the first run (change record): children of both recent parents on one heap page
    out += [("recent-samepage", w, "full") for w in writes]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=26432)
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--keys", nargs="*", default=["uuid7", "uuid4"])
    ap.add_argument("--only-target", default="", help="run only cells with this target")
    args = ap.parse_args()
    with common.connect(args.port) as conn:
        version = conn.execute("SELECT version()").fetchone()
        conn.execute("CREATE EXTENSION IF NOT EXISTS pageinspect")
        log(f"# settings: {common.settings(conn)}")
    log(f"# interleave.py (M1) {datetime.now(UTC).isoformat()} port={args.port} {version}")
    for key in args.keys:
        prep = load.prepare_fk(args.port, key, checkpoint=False)
        log(f"== key={key}: 100,000 parents x 3 children preloaded; RI plan check: {prep['plan']}")
        for target, write, loads in cells(key):
            if args.only_target and target != args.only_target:
                continue
            for order in ("phased", "serial"):
                run_cell(args.port, key, target, write, loads, order, prep["parents"], args.reps)
    common.RESULTS.mkdir(exist_ok=True)
    with (common.RESULTS / "m1.txt").open("a") as f:
        f.write("\n".join(LOG) + "\n")


if __name__ == "__main__":
    main()
