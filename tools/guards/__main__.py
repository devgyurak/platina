"""CLI entry point.

python -m tools.guards                 # full scan (all tracked + untracked files)
python -m tools.guards --changed       # files changed vs HEAD (+ untracked)
python -m tools.guards PATH [PATH...]  # specific files, or every file under a directory
python -m tools.guards i18n-stamp FILE # refresh a translation header after syncing it

A directory stands for the tracked and untracked (not ignored) files under it, and the repository
root for the full scan. A PATH that names no file (a typo, a deleted path, an empty or ignored
directory, a path outside the repository) is an error: exit code 2, and nothing is reported as
clean. The last line says how many of the files were checked (a checker applies and the text is
UTF-8); `--changed` without a changed file says that nothing was checked.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tools.guards import archlint, langlint, testlint
from tools.guards.core import ROOT, Violation, changed_files, expand, rel, repo_files


def has_checker(path: Path) -> bool:
    """Whether a checker applies to the file."""
    name = rel(path)
    return testlint.applies_to(name) or archlint.applies_to(name) or langlint.applies_to(name)


def run(paths: list[Path], *, full: bool) -> tuple[list[Violation], int]:
    """The violations, and how many of the files were checked: not one that is not UTF-8."""
    violations: list[Violation] = []
    checked = 0
    for path in filter(has_checker, paths):
        name = rel(path)
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        checked += 1
        if testlint.applies_to(name):
            violations += testlint.check(name, text)
        if archlint.applies_to(name):
            violations += archlint.check(name, text)
        if langlint.applies_to(name):
            violations += langlint.check(name, text)
    if full:
        violations += langlint.missing_translations({rel(p) for p in paths})
    return sorted(set(violations)), checked


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["i18n-stamp"]:
        for target in argv[1:]:
            print(langlint.stamp(target))
        return 0
    parser = argparse.ArgumentParser(
        prog="python -m tools.guards",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--changed", action="store_true", help="only files changed vs HEAD")
    args = parser.parse_args(argv)
    if args.changed and args.paths:
        parser.error("--changed takes no PATH")
    if args.paths:
        known = repo_files()
        paths, unmatched = expand(args.paths, known)
        if unmatched:
            names = ", ".join(str(p) for p in unmatched)
            print(f"guards: no file to check at: {names}", file=sys.stderr)
            return 2
        full = any(path.resolve() == ROOT for path in args.paths)
        paths = known if full else paths
    elif args.changed:
        paths, full = changed_files(), False
        if not paths:
            print("guards: no file changed vs HEAD, so nothing was checked", file=sys.stderr)
            return 0
    else:
        paths, full = repo_files(), True
    violations, count = run(paths, full=full)
    for v in violations:
        print(v.render(), file=sys.stderr)
    checked = f"{count} of {len(paths)} file(s) checked"
    scope = f"full scan, {checked}" if full else checked
    print(f"guards: {len(violations)} violation(s) ({scope})", file=sys.stderr)
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
