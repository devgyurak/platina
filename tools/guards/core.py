"""Shared types and helpers for the guard checkers."""

from __future__ import annotations

import ast
import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True, order=True)
class Violation:
    path: str
    line: int
    code: str
    message: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: {self.code} {self.message}"


def rel(path: Path) -> str:
    return path.resolve().relative_to(ROOT).as_posix()


def parse(source: str, path: str) -> ast.Module | Violation:
    try:
        return ast.parse(source, filename=path)
    except SyntaxError as exc:
        return Violation(path, exc.lineno or 1, "G001", f"syntax error: {exc.msg}")


def repo_files() -> list[Path]:
    """Tracked + untracked (not ignored) files."""
    out = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return [ROOT / line for line in out.splitlines() if (ROOT / line).is_file()]


def expand(arguments: Sequence[Path], known: Sequence[Path]) -> tuple[list[Path], list[Path]]:
    """The files the PATH arguments stand for, and the arguments that stand for none.

    A file stands for itself, also when git ignores it, under the name git knows it by: the
    checkers go by the name, and a case-insensitive file system opens ``Tests/x.py`` too. A
    directory stands for the ``known`` files under it. An argument outside the repository, or one
    that names nothing, is unmatched.
    """
    files: dict[Path, None] = {}
    unmatched: list[Path] = []
    for argument in arguments:
        path = argument.resolve()
        if not path.is_relative_to(ROOT):
            matches: list[Path] = []
        elif path.is_file():
            matches = [_known_name(path, known)]
        else:
            matches = [file for file in known if file.is_relative_to(path)]
        if not matches:
            unmatched.append(argument)
        files.update(dict.fromkeys(matches))
    return list(files), unmatched


def _known_name(path: Path, known: Sequence[Path]) -> Path:
    if path in known:
        return path
    same = (file for file in known if file.is_file() and os.path.samefile(file, path))
    return next(same, path)


def changed_files() -> list[Path]:
    """Files modified relative to HEAD plus untracked files (works before the first commit)."""
    has_head = (
        subprocess.run(
            ["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=ROOT, capture_output=True
        ).returncode
        == 0
    )
    diff_cmd = ["git", "diff", "--name-only", "HEAD"] if has_head else ["git", "ls-files"]
    names = set(subprocess.run(diff_cmd, cwd=ROOT, capture_output=True, text=True).stdout.split())
    names |= set(
        subprocess.run(
            ["git", "ls-files", "-o", "--exclude-standard"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        ).stdout.split()
    )
    return sorted(ROOT / n for n in names if (ROOT / n).is_file())
