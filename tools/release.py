"""Tag and changelog checks for the release workflow (``.github/workflows/release.yml``).

The workflow releases git tags on ``main``. This module checks the two things it can decide from
the tag and ``CHANGELOG.md``; the workflow itself checks that the tagged commit is on ``main`` and
that the built distributions carry the tag's version. Two tag shapes are accepted, nothing else:

- ``vX.Y.Z`` - a final release, published to PyPI, with a GitHub Release whose notes are the
  ``## [X.Y.Z]`` section of ``CHANGELOG.md`` (a final tag without that section fails);
- ``vX.Y.ZrcN`` - a release candidate, published to TestPyPI only, without a GitHub Release and
  without reading the changelog.

The version is the tag without its ``v``; both shapes are already canonical PEP 440 (no leading
zeros, no separators), so the version on the index is spelled exactly like the tag. The workflow
writes it into ``pyproject.toml`` with ``uv version --frozen`` before ``uv build``; the
``version`` committed there is a placeholder that is never bumped by hand.

Usage (the workflow appends stdout to ``$GITHUB_OUTPUT``)::

    python -m tools.release TAG --notes PATH [--changelog CHANGELOG.md]

prints ``version=`` and ``index=`` (``pypi`` / ``testpypi``) lines and, for a final tag, writes
the release notes to ``--notes``. It exits 1 with the reason on stderr, and nothing on stdout,
when the tag or the changelog does not fit. Standard library only: the workflow runs it with
``uv run --no-project`` before anything is installed.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

PYPI = "pypi"
TESTPYPI = "testpypi"

_NUMBER = r"(?:0|[1-9][0-9]*)"
_TAG = re.compile(rf"v(?P<version>{_NUMBER}\.{_NUMBER}\.{_NUMBER}(?P<rc>rc{_NUMBER})?)")
_HEADING = re.compile(r"## ")
_FENCE = re.compile(r"\s{0,3}(?:```|~~~)")
# Keep a Changelog ends the file with the version links: ``[1.0.0]: https://...``. Only those are
# dropped from the end of a section; a definition a section's own text uses stays.
_VERSION_LINK = re.compile(r"\[(?:unreleased|[0-9]+\.[0-9]+\.[0-9]+[^\]]*)\]:\s", re.IGNORECASE)


class ReleaseError(ValueError):
    """The tag or the changelog does not allow a release; the message says why."""


@dataclass(frozen=True, slots=True)
class Release:
    tag: str
    version: str
    prerelease: bool

    @property
    def index(self) -> str:
        """The package index this release goes to: release candidates to TestPyPI only."""
        return TESTPYPI if self.prerelease else PYPI


def parse_tag(tag: str) -> Release:
    match = _TAG.fullmatch(tag)
    if match is None:
        raise ReleaseError(
            f"{tag!r} is not a release tag: use vX.Y.Z or vX.Y.ZrcN "
            "(numbers without leading zeros, nothing else)"
        )
    return Release(tag=tag, version=match["version"], prerelease=match["rc"] is not None)


def release_notes(changelog: str, version: str) -> str:
    """The body of the ``## [version]`` section of ``CHANGELOG.md``: up to the next ``## ``
    heading outside a fenced code block, without the trailing version link definitions and blank
    lines."""
    lines = changelog.splitlines()
    heading = re.compile(rf"## \[{re.escape(version)}\](?:\s|$)")
    starts = [number for number, line in enumerate(lines) if heading.match(line)]
    if not starts:
        raise ReleaseError(
            f"CHANGELOG.md has no '## [{version}]' section: move the [Unreleased] entries under "
            f"'## [{version}] - <date>' before tagging"
        )
    if len(starts) > 1:
        raise ReleaseError(f"CHANGELOG.md has {len(starts)} '## [{version}]' sections")
    body: list[str] = []
    fenced = False
    for line in lines[starts[0] + 1 :]:
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced and _HEADING.match(line):
            break
        body.append(line)
    while body and (not body[-1].strip() or _VERSION_LINK.match(body[-1])):
        body.pop()
    while body and not body[0].strip():
        body.pop(0)
    if not body:
        raise ReleaseError(f"CHANGELOG.md: the '## [{version}]' section is empty")
    return "\n".join(body) + "\n"


def plan(tag: str, changelog: Path) -> tuple[Release, str | None]:
    """The release of ``tag`` and, for a final release, its notes (required). A release
    candidate does not read ``changelog``."""
    release = parse_tag(tag)
    if release.prerelease:
        return release, None
    try:
        text = changelog.read_text(encoding="utf-8")
    except OSError as error:
        raise ReleaseError(f"cannot read {changelog}: {error.strerror}") from error
    return release, release_notes(text, release.version)


def github_output(release: Release) -> str:
    return f"version={release.version}\nindex={release.index}\n"


def main(
    argv: list[str] | None = None, stdout: TextIO = sys.stdout, stderr: TextIO = sys.stderr
) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.release", description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--changelog", type=Path, default=Path("CHANGELOG.md"))
    parser.add_argument(
        "--notes", type=Path, required=True, help="where a final release's notes are written"
    )
    args = parser.parse_args(argv)
    try:
        release, notes = plan(args.tag, args.changelog)
    except ReleaseError as error:
        print(f"release: {error}", file=stderr)
        return 1
    if notes is not None:
        args.notes.write_text(notes, encoding="utf-8")
    stdout.write(github_output(release))
    return 0


if __name__ == "__main__":
    sys.exit(main())
