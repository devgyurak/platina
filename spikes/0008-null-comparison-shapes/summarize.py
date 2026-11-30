"""Spike 0008: one table per variant - probe line label, then per checker the revealed type and the
error codes on that line. Usage: uv run python summarize.py results va vb vc vd"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

res = Path(sys.argv[1])
probe = (Path(__file__).parent / "probe.py").read_text().splitlines()
labels = {
    i + 1: m.group(1) for i, text in enumerate(probe) if (m := re.search(r"# (N\d+[a-h])\b", text))
}
PY_TYPE = re.compile(r'^Type of .* is "(.*)"$', re.S)
MY = re.compile(r"probe\.py:(\d+): (error|note): (.*?)(?:  \[([a-z-]+)\])?$")


def parse(pyr: str, my: str):
    out = defaultdict(lambda: {"pt": "", "pc": set(), "mt": "", "mc": set()})
    for x in json.loads(pyr)["generalDiagnostics"]:
        n = x["range"]["start"]["line"] + 1
        if x["severity"] == "information" and (m := PY_TYPE.search(x["message"])):
            out[n]["pt"] = m[1]
        elif x["severity"] in ("error", "warning"):
            out[n]["pc"].add(x.get("rule", "<none>"))
    for line in my.splitlines():
        if m := MY.search(line):
            if m[2] == "note" and m[3].startswith("Revealed type is"):
                out[int(m[1])]["mt"] = m[3].removeprefix("Revealed type is ").strip('"')
            elif m[2] == "error":
                out[int(m[1])]["mc"].add(m[4] or "<none>")
    return out


for v in sys.argv[2:]:
    for extra in ("", "-deprecated"):
        f = res / f"{v}-probe-mypy{extra}.txt"
        if not f.exists():
            continue
        d = parse((res / f"{v}-probe-pyright.json").read_text(), f.read_text())
        print(f"### {v}{' (mypy --enable-error-code deprecated)' if extra else ''}")
        print("| line | pyright type | pyright codes | mypy type | mypy codes |")
        print("|---|---|---|---|---|")
        for n, lab in labels.items():
            r = d[n]
            print(
                f"| {lab} | `{r['pt']}` | {', '.join(sorted(r['pc'])) or '-'} | `{r['mt']}` | {', '.join(sorted(r['mc'])) or '-'} |"
            )
        print()
