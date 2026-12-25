"""``.sql`` files as queries: ``-- name: order_stats`` begins one, ``:since`` is a parameter
(design 4.9).

Two comments under the name say what a database does not: ``-- not null: day, orders`` names
columns that are never NULL, and ``-- optional: status`` parameters that may be ``None``.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from keyword import iskeyword
from pathlib import Path
from typing import Final, NoReturn
from unicodedata import normalize

from platina.core.errors import UsageError

_RESERVED: Final = frozenset({"int", "float", "str", "bool"})
"""Names that a generated annotation uses."""


def refused_name(name: str, /) -> str | None:
    """Why ``name`` cannot be a field, an argument or a function of a generated module, whose own
    names begin with ``_``; ``None`` when it can."""
    if not name.isidentifier():
        return "is not a name in Python"
    if normalize("NFKC", name) != name:
        return "is another name in Python, which writes such letters as others"
    if name.startswith("_"):
        return "begins with `_`, as the module's own names do"
    if iskeyword(name):
        return "is a keyword of Python"
    if name in _RESERVED:
        return "is a class that the module uses"
    return None


_DIRECTIVE: Final = re.compile(r"--\s*(name|not null|optional)\s*:(.*)", re.IGNORECASE)
_NAME: Final = re.compile(r"[a-z][a-z0-9_]*")
_TOKEN: Final = re.compile(
    r"""
      --[^\n]*
    | (?<![\w$]) [eE]' (?: [^'\\] | \\. | '' )* '
    | ' (?: [^'] | '' )* '
    | " (?: [^"] | "" )* "
    | (?<![\w$]) \$ (?P<tag> [A-Za-z_\x80-\U0010ffff][\w\x80-\U0010ffff]* )? \$ .*? \$ (?P=tag) \$
    | (?<![\w$]) \$\$ .*? \$\$
    | (?P<comment> /\* )
    | ::
    | (?P<number> (?<![\w$]) \$[0-9]+ )
    | (?<!:) : (?P<parameter> [A-Za-z_]\w* )
    """,
    re.VERBOSE | re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class Sql:
    """A query of a file. ``texts`` and ``parameters`` alternate, beginning and ending with a
    text."""

    file: Path
    line: int
    name: str
    texts: tuple[str, ...]
    parameters: tuple[str, ...]
    not_null: frozenset[str]
    optional: frozenset[str]

    @property
    def names(self) -> tuple[str, ...]:
        """The parameters, each once, in the order they come."""
        return tuple(dict.fromkeys(self.parameters))

    def numbered(self) -> str:
        """The statement as PostgreSQL's protocol takes it."""
        names = self.names
        first, *rest = self.texts
        slots = (f"${names.index(one) + 1}" for one in self.parameters)
        return first + "".join(slot + text for slot, text in zip(slots, rest, strict=True))

    def fail(self, message: str, hint: str) -> NoReturn:
        raise failure(self.file, self.line, f"{self.name}: {message}", hint)


def failure(file: Path, line: int, message: str, hint: str) -> UsageError:
    return UsageError(message, details=(("File", f"{file}:{line}"),), hint=hint)


def text_of(file: Path, /) -> str:
    """The text of a ``.sql`` file, without the mark that some editors begin it with."""
    return file.read_text(encoding="utf-8-sig")


def queries_of(file: Path, /) -> list[Sql]:
    """The queries of a file, in their order."""
    text = text_of(file)
    if "\0" in text:
        raise failure(file, 1, "the file has a NUL character", "remove it: no SQL has one")
    said = list(_directives(text))
    starts = [one for one in said if one.kind == "name"]
    before = text[: starts[0].start] if starts else text
    if not starts or _without_comments(before).strip():
        raise failure(
            file,
            1,
            "the file has SQL that belongs to no query",
            "write `-- name: order_stats` above each query",
        )
    ends = [*(one.start for one in starts[1:]), len(text)]
    return [
        _query(file, text, one, end, [other for other in said if one.start < other.start < end])
        for one, end in zip(starts, ends, strict=True)
    ]


def _query(file: Path, whole: str, head: _Directive, end: int, said: list[_Directive]) -> Sql:
    name, line = head.value.strip(), whole.count("\n", 0, head.start) + 1
    refused = (
        refused_name(name)
        if _NAME.fullmatch(name)
        else "has more than small letters, digits and `_`, or does not begin with a letter"
    )
    if refused is not None:
        raise failure(
            file,
            line,
            f"{name!r} is not a name for a query: it {refused}",
            "it becomes a function: rename it",
        )
    kept: list[str] = []
    named: dict[str, set[str]] = {"not null": set(), "optional": set()}
    start = head.end
    for directive in said:
        kept.append(whole[start : directive.start])
        named[directive.kind] |= {one.strip() for one in directive.value.split(",")} - {""}
        start = directive.end
    text = "".join([*kept, whole[start:end]]).strip().rstrip(";").rstrip()
    texts, parameters = _split(file, line, name, text)
    not_null, optional = frozenset(named["not null"]), frozenset(named["optional"])
    found = Sql(file, line, name, texts, parameters, not_null, optional)
    if not _without_comments(text).strip():
        found.fail("there is no SQL under the name", "write the query, or remove the name")
    for one in found.names:
        if (refused := refused_name(one)) is not None:
            found.fail(
                f":{one} is not a name for a parameter: it {refused}",
                "it becomes an argument: rename it",
            )
    if unknown := sorted(found.optional - set(found.parameters)):
        found.fail(f"no parameter is named {', '.join(unknown)}", "correct `-- optional:`")
    return found


@dataclass(frozen=True, slots=True)
class _Directive:
    """A line of its own that says something: ``-- kind: value``."""

    start: int
    end: int
    kind: str
    value: str


def _directives(text: str) -> Iterator[_Directive]:
    """Those of ``text``. What looks like one in a string or in a block comment is none."""
    for at, end, token in _tokens(text):
        start = text.rfind("\n", 0, at) + 1
        found = _DIRECTIVE.fullmatch(token[0].rstrip())
        if found is not None and not text[start:at].strip():
            yield _Directive(start, min(end + 1, len(text)), found[1].lower(), found[2])


def _split(file: Path, line: int, name: str, sql: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The text around the parameters. What only looks like one, in a string, a quoted name or a
    comment, stays text."""
    texts: list[str] = []
    parameters: list[str] = []
    start = 0
    for at, end, found in _tokens(sql):
        if found["number"]:
            raise failure(
                file,
                line,
                f"{name}: {found['number']} is a parameter without a name",
                "name it (`:since`): it becomes an argument of the function",
            )
        if found["parameter"]:
            texts.append(sql[start:at])
            parameters.append(found["parameter"])
            start = end
    return (*texts, sql[start:]), tuple(parameters)


def _tokens(sql: str) -> Iterator[tuple[int, int, re.Match[str]]]:
    at = 0
    while (found := _TOKEN.search(sql, at)) is not None:
        at = _end_of_comment(sql, found.start()) if found["comment"] else found.end()
        yield found.start(), at, found


def _end_of_comment(sql: str, start: int) -> int:
    """PostgreSQL's block comments nest."""
    depth = 0
    for one in re.finditer(r"/\*|\*/", sql[start:]):
        depth += 1 if one[0] == "/*" else -1
        if depth == 0:
            return start + one.end()
    return len(sql)


def _without_comments(sql: str) -> str:
    kept: list[str] = []
    start = 0
    for at, end, found in _tokens(sql):
        if found["comment"] or found[0].startswith("--"):
            kept.append(sql[start:at])
            start = end
    return "".join([*kept, sql[start:]])
