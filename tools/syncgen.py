"""Generate the sync modules from their async sources (design section 10.5).

The async module is the one people edit; its sync twin is written by this tool:

    uv run python -m tools.syncgen           # write every generated module
    uv run python -m tools.syncgen --check   # exit 1 when one is out of date (CI, make check)

It works on tokens, not on the syntax tree, so comments and layout survive: ``async`` and
``await`` are dropped, names are replaced from ``NAMES``, and ``TEXT`` replaces what is no single
name. ruff formats the result. A name with ``async`` in it that ``NAMES`` does not list is an
error, and so is one of ``ASYNC_ONLY``, a string with an ``Async...`` name in it, and a pair of
modules in ``src/`` that ``MODULES`` does not list.
"""

import io
import re
import subprocess
import sys
import tokenize
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parent.parent
MODULES: Final = (
    ("src/platina/drivers/psycopg/async_.py", "src/platina/drivers/psycopg/sync_.py"),
    ("src/platina/runners/async_.py", "src/platina/runners/sync_.py"),
)

NAMES: Final[Mapping[str, str]] = {
    "__aenter__": "__enter__",
    "__aexit__": "__exit__",
    "aclose": "close",
    "AsyncConnectionPool": "ConnectionPool",
    "AsyncCursor": "Cursor",
    "AsyncExitStack": "ExitStack",
    "AsyncGenerator": "Generator",
    "AsyncPsycopgDriver": "SyncPsycopgDriver",
    "AsyncSession": "Session",
    "AsyncSessionSource": "SessionSource",
    "AsyncHeldSession": "SyncHeldSession",
    "_AsyncPsycopgSession": "_SyncPsycopgSession",
    "async_check_connection": "check_connection",
    "asynccontextmanager": "contextmanager",
    "drive_async": "drive_sync",
    "enter_async_context": "enter_context",
    "InterruptibleConnection": "PlainConnection",
    "interruptible": "uninterrupted",
    "held_async": "held_sync",
    "shielded": "unshielded",
}
ASYNC_ONLY: Final = frozenset(
    {
        "anyio", "asyncio", "aiter", "anext", "__aiter__", "__anext__", "__await__", "aclosing",
        "to_thread", "checkpoint", "checkpoint_if_cancelled",
    }
)  # fmt: skip
"""Names without ``async`` in them that mean nothing in a sync module."""
TEXT: Final = (
    ("from anyio import sleep", "from time import sleep"),
    ("async with AsyncPsycopgDriver", "with SyncPsycopgDriver"),
    ('"""Async psycopg driver', '"""Sync psycopg driver'),
    ('"""The async runner', '"""The sync runner'),
)
"""Applied first, to the whole text, so also inside strings."""

_ASYNC_NAME: Final = re.compile(r"_?Async[A-Z]\w*")

HEADER: Final = "# Generated from {source} by tools/syncgen.py. Do not edit.\n"


class UnknownName(Exception):
    """A name that is async and has no sync counterpart in ``NAMES``."""


def generated(source: str, name: str) -> str:
    """The sync twin of the async module ``source``, not yet formatted. ``name`` is its path."""
    for old, new in TEXT:
        source = source.replace(old, new)
    lines = source.splitlines(keepends=True)
    kept = _sync_tokens(tokenize.generate_tokens(io.StringIO(source).readline), lines)
    return HEADER.format(source=name) + _joined(lines, kept)


type _Piece = tuple[tuple[int, int], tuple[int, int], str]
"""Where a token was, and what stands there now."""


def _sync_tokens(tokens: Iterator[tokenize.TokenInfo], lines: Sequence[str]) -> list[_Piece]:
    pieces: list[_Piece] = []
    for token in tokens:
        if token.type in (tokenize.STRING, tokenize.FSTRING_MIDDLE):
            if (found := _ASYNC_NAME.search(token.string)) is not None:
                raise UnknownName(
                    f"line {token.start[0]}: add {found[0]} to TEXT, it is in a string"
                )
            continue
        if token.type != tokenize.NAME:
            continue
        if token.string in ("async", "await"):
            line, end = token.end
            after = end + (lines[line - 1][end : end + 1] == " ")
            pieces.append((token.start, (line, after), ""))
        elif token.string in NAMES:
            pieces.append((token.start, token.end, NAMES[token.string]))
        elif "async" in token.string.lower() or token.string in ASYNC_ONLY:
            raise UnknownName(f"line {token.start[0]}: add {token.string} to tools/syncgen.py")
    return pieces


def _joined(lines: Sequence[str], pieces: Sequence[_Piece]) -> str:
    out = list(lines)
    for (row, start), (_, end), text in reversed(pieces):
        line = out[row - 1]
        out[row - 1] = line[:start] + text + line[end:]
    return "".join(out)


def formatted(text: str) -> str:
    """``text`` as ruff leaves it, with its imports in order."""
    for command in (["check", "--fix-only", "--select", "I,F401,F811"], ["format"]):
        ran = subprocess.run(
            [
                sys.executable,
                "-m",
                "ruff",
                *command,
                "--stdin-filename",
                "src/platina/sync_.py",
                "-",
            ],
            input=text,
            capture_output=True,
            text=True,
            cwd=ROOT,
            check=True,
        )
        text = ran.stdout
    return text


def unlisted_modules(root: Path) -> list[str]:
    """The ``async_.py`` files with a ``sync_.py`` beside them that nobody generates."""
    pairs = (
        path.relative_to(root).as_posix()
        for path in sorted((root / "src").rglob("async_.py"))
        if path.with_name("sync_.py").exists()
    )
    listed = {source for source, _ in MODULES}
    return [path for path in pairs if path not in listed]


def main(argv: Sequence[str]) -> int:
    check = "--check" in argv
    if unlisted := unlisted_modules(ROOT):
        print(f"not in MODULES of tools/syncgen.py: {', '.join(unlisted)}", file=sys.stderr)
        return 1
    stale = 0
    for source, target in MODULES:
        text = formatted(generated((ROOT / source).read_text(encoding="utf-8"), source))
        path = ROOT / target
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        stale += 1
        if check:
            print(f"{target} is out of date: run `make sync-gen`", file=sys.stderr)
        else:
            path.write_text(text, encoding="utf-8")
            print(f"wrote   {target}")
    return 1 if check and stale else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
