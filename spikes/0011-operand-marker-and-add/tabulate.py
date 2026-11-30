"""Print one row per `# A..` / `# R..` probe line: the rules pyright and the codes mypy report on it.

Usage: tabulate.py PYRIGHT_JSON MYPY_TXT PROBE_FILE
"""

import json
import re
import sys

with open(sys.argv[1]) as f:
    report = json.load(f)
with open(sys.argv[2]) as f:
    mypy_lines = f.read().splitlines()
with open(sys.argv[3]) as f:
    probe_lines = f.read().splitlines()
pyright: dict[int, set[str]] = {}
for d in report["generalDiagnostics"]:
    pyright.setdefault(d["range"]["start"]["line"] + 1, set()).add(d.get("rule", "?"))
mypy: dict[int, set[str]] = {}
for line in mypy_lines:
    m = re.match(r".*?:(\d+): error: .*\[([a-z-]+)\]$", line.strip())
    if m:
        mypy.setdefault(int(m.group(1)), set()).add(m.group(2))
for n, src in enumerate(probe_lines, 1):
    t = re.search(r"# ([AR]\d+.*)", src)
    if t:
        p = ",".join(sorted(pyright.get(n, set()))) or "accepts"
        m = ",".join(sorted(mypy.get(n, set()))) or "accepts"
        print(f"{t.group(1)[:44]:44} | pyright {p} | mypy {m}")
