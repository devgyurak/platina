"""Prints the markdown tables of the write-up from results/*.jsonl (throwaway).

uv run python spikes/0005-entity-key-generators/summarize.py m2|m3|m4|m5|m6 [--dir results]
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import common


def load(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def mr(xs: list[float], fmt: str = "{:.2f}") -> str:
    """median (min-max)"""
    xs = [x for x in xs if x is not None]
    if not xs:
        return "-"
    med = fmt.format(common.median(xs))
    if len(xs) == 1 or min(xs) == max(xs):
        return med
    return f"{med} ({fmt.format(min(xs))}-{fmt.format(max(xs))})"


def pct(xs: list[float], digits: int = 2) -> str:
    return mr([100 * x for x in xs if x is not None], "{:." + str(digits) + "f}")


def first_fail(m: dict[str, Any]) -> float | None:
    return m["extra"].get("fail_attempt_1", 0) / m["commands"] if m["commands"] else None


def where(rs: list[dict[str, Any]], kind: str, top: int = 3) -> str:
    c: Counter[str] = Counter()
    for r in rs:
        for k, v in r[kind]["error_detail"].items():
            stmt, state, msg = [*k.split(" | "), "", "", ""][:3]
            reason = ""
            if "Reason code: " in k:
                reason = k.split("Reason code: ")[-1].replace("Canceled on ", "")
                reason = reason.replace("identification as a pivot", "pivot").rstrip(".")
            elif "concurrent update" in msg:
                reason = "concurrent update"
            c[
                f"{stmt.split(' (')[0].replace('INSERT INTO ', 'INS ')} {state} {reason}".strip()
            ] += v
    total = sum(c.values())
    if not total:
        return "-"
    return "; ".join(f"{k} {100 * v / total:.0f}%" for k, v in c.most_common(top))


def host(rs: list[dict[str, Any]]) -> str:
    xs = [r["host_during"]["mean_external_pct"] for r in rs]
    return f"{min(xs):.0f}-{max(xs):.0f}"


def rate_cols(rs: list[dict[str, Any]], kind: str) -> list[str]:
    ms = [r[kind] for r in rs]
    dur = [r["duration_s"] for r in rs]
    return [
        str(len(rs)),
        pct([m["rate_40001_per_attempt"] for m in ms]),
        pct([first_fail(m) for m in ms]),
        pct([m["exhausted_share"] for m in ms], 3),
        str(sum(m["exhausted"] for m in ms)),
        mr([m["attempts"] / m["commits"] if m["commits"] else None for m in ms], "{:.3f}"),
        mr([m["commits"] / d for m, d in zip(ms, dur, strict=True)], "{:.0f}"),
        mr([m["latency_p99_ms"] for m in ms], "{:.1f}"),
    ]


HEAD = (
    "| Runs | 40001 / attempt % | 1st-attempt fail % | RetryExhausted % of cmds | Exhausted (sum) "
    "| Attempts / commit | Commits/s | Latency p99 ms |"
)


def m2(d: Path) -> None:
    rs = load(d / "m2.jsonl")
    g: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for r in rs:
        g[(r["shape"], r["workers"], r["key"])].append(r)
    print(
        "| Shape | Workers | Key " + HEAD + " Failing statement | In flight | Plan idx | Host % |"
    )
    print("|---" * 15 + "|")
    for (shape, w, key), grp in sorted(g.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        plan = all(r["plan"]["index_scan"] for r in grp)
        print(
            f"| {shape} | {w} | {key} | "
            + " | ".join(rate_cols(grp, "create"))
            + f" | {where(grp, 'create')} | {mr([r['mean_inflight_txn'] for r in grp], '{:.1f}')}"
            f" | {plan} | {host(grp)} |"
        )


def m3(d: Path) -> None:
    rs = load(d / "m3.jsonl")
    g: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rs:
        g[(r["key"], r["n"])].append(r)

    def order(kv: tuple[tuple[str, str], Any]) -> tuple[int, int]:
        key, n = kv[0]
        return (["uuid7", "uuid4", "tbucket"].index(key), -1 if n == "own" else int(n))

    print("| Key | N " + HEAD + " Entries / commit | Leaf live_items median (rightmost) | Host % |")
    print("|---" * 14 + "|")
    for (key, n), grp in sorted(g.items(), key=order):
        epc = []
        for r in grp:
            m = r["window"]
            after = sum(
                v
                for k, v in m["error_detail"].items()
                if k.split(" | ")[0].startswith(
                    ("INSERT INTO k5_outbox", "SELECT pg_current_xact", "COMMIT")
                )
            )
            epc.append((m["commits"] + after) / m["commits"] if m["commits"] else None)
        leaf = mr([r["leaf"]["median_live_items"] for r in grp], "{:.0f}")
        right = mr([r["leaf"]["rightmost_live_items"] for r in grp], "{:.0f}")
        print(
            f"| {key} | {n} | "
            + " | ".join(rate_cols(grp, "window"))
            + f" | {mr(epc, '{:.2f}')} | {leaf} ({right}) | {host(grp)} |"
        )


def m4(d: Path) -> None:
    rs = load(d / "m4.jsonl")
    g: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for r in rs:
        g[(r["bump"], r["workers"], r["key"])].append(r)
    print(
        "| Bump | Workers | Key | Command "
        + HEAD
        + " Failing statement | Target age median/p90 | HOT % | Host % |"
    )
    print("|---" * 17 + "|")
    for (bump, w, key), grp in sorted(g.items()):
        for kind in ("add_child", "create"):
            hot = []
            for r in grp:
                h = r["hot"].get("k5_parent")
                hot.append(h[1] / h[0] if h and h[0] else None)
            age = "/".join(
                mr([r["target_age"][k] for r in grp if "target_age" in r], "{:.0f}")
                for k in ("median", "p90")
            )
            print(
                f"| {bump} | {w} | {key} | {kind} | "
                + " | ".join(rate_cols(grp, kind))
                + f" | {where(grp, kind)} | {age if kind == 'add_child' else ''} | "
                f"{pct(hot, 0) if kind == 'add_child' else ''} | {host(grp)} |"
            )


def m5(d: Path) -> None:
    rs = load(d / "m5.jsonl")
    g: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for r in rs:
        g[(r["workload"], r["rate"], r.get("gap", 0), r["key"])].append(r)
    print(
        "| Workload | Rate | Gap ms | Key | Command | Runs | Commands (sum) | 40001 / attempt % "
        "| 1st-attempt fail % | RetryExhausted (sum) | RetryExhausted % pooled | Mean txns in flight "
        "| Achieved /s | Saturated runs | Latency p99 ms | Host % |"
    )
    print("|---" * 16 + "|")
    for (wl, rate, gap, key), grp in sorted(g.items()):
        kinds = [k for k in ("create", "add_child", "window") if k in grp[0]]
        for kind in kinds:
            ms = [r[kind] for r in grp]
            cmds = sum(m["commands"] for m in ms)
            exh = sum(m["exhausted"] for m in ms)
            print(
                f"| {wl} | {rate} | {gap} | {key} | {kind} | {len(grp)} | {cmds} | "
                f"{pct([m['rate_40001_per_attempt'] for m in ms], 3)} | "
                f"{pct([first_fail(m) for m in ms], 3)} | {exh} | "
                f"{100 * exh / cmds if cmds else 0:.4f} | "
                f"{mr([r['mean_inflight_txn'] for r in grp])} | "
                f"{mr([r['achieved_rate'] for r in grp], '{:.0f}')} | "
                f"{sum(bool(r['saturated']) for r in grp)} | "
                f"{mr([m['sched_latency_p99_ms'] for m in ms], '{:.1f}')} | {host(grp)} |"
            )


def m6(d: Path) -> None:
    rs = load(d / "m6.jsonl")
    g: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for r in rs:
        g[(r["size"], r["phase"], r["gen"])].append(r)
    print(
        "| Size | Phase | Key | Runs | Inserts/s | 30 s windows inserts/s | WAL B/insert "
        "| WAL B/insert, whole cycles | WAL B/insert without FPI | FPI / insert | FPI B/insert "
        "| Splits / 1k inserts | Index MiB start-end | Checkpoints t/r/done | Idx blks read/insert "
        "| Latency p50/p99 ms | walinspect coverage | Host % |"
    )
    print("|---" * 18 + "|")
    for (size, phase, gen), grp in sorted(g.items()):
        win = [x for r in grp for x in r["window_inserts_per_s"]]
        idx = "; ".join(
            f"{r['pre']['index_bytes'] / 2**20:.0f}-{r['post']['index_bytes'] / 2**20:.0f}"
            for r in grp
        )
        cps = "; ".join(
            f"{r['delta']['cp_timed']}/{r['delta']['cp_requested']}/{r['delta']['cp_done']}"
            for r in grp
        )
        print(
            f"| {size} | {phase} | {gen} | {len(grp)} | "
            f"{mr([r['inserts_per_s'] for r in grp], '{:.0f}')} | {mr(win, '{:.0f}')} | "
            f"{mr([r['wal_bytes_per_insert'] for r in grp], '{:.0f}')} | "
            f"{mr([r['whole_cycles'].get('wal_bytes_per_insert') for r in grp], '{:.0f}')} | "
            f"{mr([r['wal_bytes_per_insert_without_fpi'] for r in grp], '{:.0f}')} | "
            f"{mr([r['fpi_per_insert'] for r in grp], '{:.4f}')} | "
            f"{mr([r['fpi_bytes_per_insert'] for r in grp], '{:.0f}')} | "
            f"{mr([r['splits_per_1k_inserts'] for r in grp], '{:.2f}')} | {idx} | {cps} | "
            f"{mr([r['delta']['idx_read'] / r['inserts'] for r in grp], '{:.3f}')} | "
            f"{mr([r['lat_p50_ms'] for r in grp], '{:.2f}')}/{mr([r['lat_p99_ms'] for r in grp], '{:.2f}')} | "
            f"{mr([r['walinspect'].get('coverage') for r in grp], '{:.2f}')} | {host(grp)} |"
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["m2", "m3", "m4", "m5", "m6"])
    ap.add_argument("--dir", default=str(common.RESULTS))
    a = ap.parse_args()
    {"m2": m2, "m3": m3, "m4": m4, "m5": m5, "m6": m6}[a.what](Path(a.dir))


if __name__ == "__main__":
    main()
