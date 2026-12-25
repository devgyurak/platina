"""Where the queries of an app are, and where their functions go: ``shop/billing/queries/*.sql``
becomes ``shop/billing/generated/sql.py`` (design 4.9)."""

import importlib.util
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from platina.codegen.source import Sql, queries_of
from platina.core.errors import UsageError

QUERIES: Final = "queries"
GENERATED: Final = "generated"
MODULE: Final = "sql"


@dataclass(frozen=True, slots=True)
class QueryPackage:
    """A package with a folder of queries."""

    name: str
    folder: Path

    @property
    def target(self) -> Path:
        return self.folder / GENERATED / f"{MODULE}.py"

    def queries(self) -> list[Sql]:
        """Those of every file, in the order of the files' names."""
        return [one for file in sql_files(self.folder) for one in queries_of(file)]


def sql_files(package: Path, /) -> list[Path]:
    return sorted((package / QUERIES).glob("*.sql"))


def query_packages(modules: Sequence[str], /) -> list[QueryPackage]:
    """The packages that have queries or had some: a listed package and those under it, and the
    package a listed module is in."""
    found: dict[Path, QueryPackage] = {}
    for name, root, below in _roots(modules):
        for folder in _with_queries(root, below):
            inner = ".".join([name, *folder.relative_to(root).parts])
            found.setdefault(folder, QueryPackage(inner, folder))
    return sorted(found.values(), key=lambda one: one.name)


def searched_packages(modules: Sequence[str], /) -> list[str]:
    """Where :func:`query_packages` looks."""
    return sorted({name for name, _, _ in _roots(modules)})


def _roots(modules: Sequence[str]) -> Iterator[tuple[str, Path, bool]]:
    """A package to search, its folder and whether those under it count too."""
    for listed in modules:
        spec = importlib.util.find_spec(listed)
        if spec is None:
            continue
        name, places = listed, spec.submodule_search_locations
        if places is None and spec.parent:
            name = spec.parent
            package = importlib.util.find_spec(name)
            places = None if package is None else package.submodule_search_locations
        for place in places or ():
            yield name, Path(place), name == listed


def _with_queries(root: Path, below: bool) -> Iterator[Path]:
    start = "**/" if below else ""
    for file in root.glob(f"{start}{QUERIES}/**/*.sql"):
        if file.parent.name != QUERIES:
            raise UsageError(
                f"{file} is in a folder under `{QUERIES}`, where no query is looked for",
                hint=f"move it: the queries of a package are the files `{QUERIES}/*.sql`",
            )
        yield file.parent.parent
    for file in root.glob(f"{start}{GENERATED}/{MODULE}.py"):
        yield file.parent.parent
