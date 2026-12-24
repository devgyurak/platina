"""Helpers for testing tools/guards and tools/typetests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from collections.abc import Mapping
from pathlib import Path

from tools import typetests
from tools.guards import archlint, langlint, testlint
from tools.guards.core import ROOT
from tools.hooks import agent_hook


def lint_test_module(source: str, path: str = "tests/unit/test_sample.py") -> list[str]:
    return sorted(v.code for v in testlint.check(path, textwrap.dedent(source)))


def lint_src_module(source: str, path: str = "src/platina/cli/sample.py") -> list[str]:
    return sorted(v.code for v in archlint.check(path, textwrap.dedent(source)))


def lint_language(source: str, path: str = "src/platina/sample.py") -> list[str]:
    return sorted(v.code for v in langlint.check(path, textwrap.dedent(source)))


def pyright_json(*errors: tuple[str, int, str], warnings: tuple[tuple[str, int], ...] = ()) -> str:
    """A minimal ``pyright --outputjson`` payload: errors as (file, 1-based line, rule)."""
    diags = [
        {"file": path, "severity": "error", "rule": rule, "range": {"start": {"line": line - 1}}}
        for path, line, rule in errors
    ] + [
        {"file": path, "severity": "warning", "range": {"start": {"line": line - 1}}}
        for path, line in warnings
    ]
    return json.dumps({"generalDiagnostics": diags})


def judged(
    path: str, source: str, pyright: dict[int, set[str]], mypy: dict[int, set[str]]
) -> list[str]:
    """``checker:line`` for every problem ``typetests.judge`` reports."""
    problems = typetests.judge(
        path, textwrap.dedent(source), {"pyright": {path: pyright}, "mypy": {path: mypy}}
    )
    return sorted(f"{p.message.split(':', 1)[0]}:{p.line}" for p in problems)


def hook_paths(tool_input: Mapping[str, object]) -> list[str]:
    return agent_hook.extract_paths(tool_input)


def stamped_translation(source: str, body: str, *, source_sha: str, own_sha: str) -> str:
    """A translation text with an i18n header carrying the given hashes."""
    header = (
        f"<!-- i18n: source={source} source-sha256={source_sha} translation-sha256={own_sha} -->"
    )
    return f"{header}\n{body}"


def guarded_repository(directory: Path, files: Mapping[str, str]) -> Path:
    """A git repository at ``directory`` with this checkout's guards, holding ``files``.

    The guards find their root from their own path, so the copy checks only this repository: a
    test never writes a violation into the checkout, where another scan would report it.
    """
    root = directory / "repository"
    copied = {
        "__init__.py",
        *(f"guards/{file.name}" for file in (ROOT / "tools/guards").glob("*.py")),
    }
    contents = {f"tools/{name}": (ROOT / "tools" / name).read_text() for name in copied}
    contents[langlint.CONFIG_PATH] = "languages = []\n[required]\n"
    for name, text in {**contents, **files}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git(root, "init", "--quiet")
    return root


def _environment() -> dict[str, str]:
    """This process's environment without anything of git's.

    A git hook and ``git rebase --exec`` export ``GIT_DIR`` in a linked worktree: inherited, it
    makes every command here act on the developer's repository. The machine's configuration and
    ignore lists would decide which files the guards see.
    """
    inherited = {name: text for name, text in os.environ.items() if not name.startswith("GIT_")}
    isolated = {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.excludesFile",
        "GIT_CONFIG_VALUE_0": os.devnull,
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    return {**inherited, **isolated}


def git(root: Path, *arguments: str) -> None:
    """Run git in ``root`` with no configuration of the machine and a fixed author."""
    identity = ("-c", "user.name=test", "-c", "user.email=test@example.invalid")
    subprocess.run(["git", *identity, *arguments], cwd=root, env=_environment(), check=True)


def commits(root: Path) -> int:
    """How many commits the repository at ``root`` has."""
    command = ["git", "rev-list", "--all", "--count"]
    result = subprocess.run(
        command, cwd=root, env=_environment(), capture_output=True, text=True, check=True
    )
    return int(result.stdout)


def commit_everything(root: Path) -> None:
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "--message", "everything")


def run_guards(root: Path, *arguments: str) -> tuple[int, str]:
    """Exit code and last line of ``python -m tools.guards`` with ``arguments``, run in ``root``."""
    command = [sys.executable, "-m", "tools.guards", *arguments]
    result = subprocess.run(
        command, cwd=root, env=_environment(), capture_output=True, text=True, check=False
    )
    return result.returncode, result.stderr.splitlines()[-1]
