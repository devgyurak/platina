"""``platina gen``: describe the queries on a database, and write their modules; ``--check``: say
which are out of date, without one (ADR-0019)."""

from collections.abc import Sequence
from pathlib import Path

from platina.codegen.packages import (
    GENERATED,
    QueryPackage,
    query_packages,
    searched_packages,
)
from platina.codegen.render import (
    digest,
    is_generated,
    named_entities,
    rendered,
    row_class,
    written_digest,
)
from platina.codegen.source import Sql
from platina.core.errors import UsageError
from platina.core.schema.entities import EntityMap
from platina.core.schema.mapping import ColumnKind
from platina.drivers.errors import database_error
from platina.drivers.interface import DatabaseFault, SessionUnavailable
from platina.drivers.psycopg.describe import Described, column_types, describe
from platina.sql.dialects.postgresql.compiler import RESULT_KINDS


def generate(modules: Sequence[str], entities: EntityMap, dsn: str, /) -> str:
    """Write the module of every package that has queries, and say which changed. The database
    has the tables of the queries; nothing in it is read or changed."""
    packages = [(one, _named(one)) for one in query_packages(modules)]
    every = [query for _, queries in packages for query in queries]
    tables = [info.table for info in entities.entities]
    try:
        found = describe(dsn, [one.numbered() for one in every], tables) if every else []
    except SessionUnavailable as unavailable:
        raise database_error(unavailable.fault, usecase=None) from unavailable
    _refuse_other_types(every, entities, dsn)
    described = {id(one): _described(one, answer) for one, answer in zip(every, found, strict=True)}
    texts = [
        (package, rendered(package, [(one, described[id(one)]) for one in queries], entities))
        for package, queries in packages
        if queries
    ]
    lines = [_write(package.target, text) for package, text in texts]
    lines += [f"{_left(one)}\n" for one, queries in packages if not queries and _ours(one)]
    return "".join(lines) or _none(modules)


def _refuse_other_types(queries: Sequence[Sql], entities: EntityMap, dsn: str) -> None:
    """The tables have the columns that the entities declare. A module made from others would
    count as up to date, because the check compares with what is declared."""
    named = named_entities(queries, entities)
    if not named:
        return
    found = column_types(dsn, [info.table for info in named])
    known = {table for table, _ in found}
    differences: list[str] = []
    for info in named:
        for column in info.columns if info.table in known else ():
            has = found.get((info.table, column.name))
            if has is None:
                differences.append(f"{info.table} has no column {column.name}")
            elif has.array or has.enum or RESULT_KINDS.get(has.oid) != _stored(column.type.kind):
                differences.append(
                    f"{info.table}.{column.name} is {has.name}, and declared as "
                    f"{_stored(column.type.kind)}"
                )
    if differences:
        raise UsageError(
            "the database does not have what the entities declare: " + "; ".join(differences),
            hint="migrate it first: a module made from it would count as up to date afterwards",
        )


def _stored(kind: ColumnKind) -> ColumnKind:
    return "text" if kind in ("varchar", "enum_text") else kind


def check(modules: Sequence[str], entities: EntityMap, /) -> str:
    """``UsageError`` naming every module that ``platina gen`` would write anew."""
    stale: list[str] = []
    packages = query_packages(modules)
    for package in packages:
        queries = _named(package)
        if not queries:
            stale += [_left(package)] if _ours(package) else []
        elif _digest_of(package.target) != digest(package, queries, entities):
            stale.append(f"{_shown(package.target)} is out of date")
    if stale:
        raise UsageError("; ".join(stale), hint="run `platina gen` and commit what it writes")
    return "the generated queries are up to date\n" if packages else _none(modules)


def _none(modules: Sequence[str]) -> str:
    searched = ", ".join(searched_packages(modules)) or "the app's packages"
    return f"no queries in {searched}: write `queries/<name>.sql` in a package\n"


def _named(package: QueryPackage) -> list[Sql]:
    """The queries, whose names and classes of rows differ."""
    queries = package.queries()
    seen: dict[str, Sql] = {}
    for one in queries:
        other = seen.setdefault(row_class(one.name), one)
        if other is not one:
            one.fail(
                f"{other.name} in {other.file.name} gives the same class {row_class(one.name)}",
                "the queries of a package have different names",
            )
    return queries


def _described(query: Sql, found: Described | DatabaseFault) -> Described:
    if isinstance(found, DatabaseFault):
        raise database_error(
            DatabaseFault(
                found.sqlstate,
                f"{query.name} ({query.file}:{query.line}): {found.message}",
                found.constraint,
                found.table,
                found.schema,
                found.cause,
                found.source_file,
            ),
            usecase=None,
        )
    return found


def _write(target: Path, text: str) -> str:
    compile(text, str(target), "exec")  # a module that cannot be imported is never written
    taken = target.parent.with_suffix(".py")
    if taken.exists():
        raise UsageError(
            f"{_shown(taken)} is in the way of the package `{GENERATED}`",
            hint=f"rename it: the queries of the package go to `{GENERATED}/{target.name}`",
        )
    if target.exists():
        before = target.read_text(encoding="utf-8")
        if before == text:
            return f"{_shown(target)} is up to date\n"
        if not is_generated(before):
            raise UsageError(
                f"{_shown(target)} was not written by `platina gen`",
                hint=f"move it: `{GENERATED}/{target.name}` is where the queries of the package go",
            )
    target.parent.mkdir(exist_ok=True)
    package = target.parent / "__init__.py"
    if not package.exists():
        package.write_text('"""Written by `platina gen`."""\n', encoding="utf-8")
    target.write_text(text, encoding="utf-8")
    return f"wrote {_shown(target)}\n"


def _digest_of(target: Path) -> str | None:
    return written_digest(target.read_text(encoding="utf-8")) if target.exists() else None


def _ours(package: QueryPackage) -> bool:
    return package.target.exists() and is_generated(package.target.read_text(encoding="utf-8"))


def _left(package: QueryPackage) -> str:
    return f"{package.name} has no queries any more: delete {_shown(package.target)}"


def _shown(target: Path) -> str:
    here = Path.cwd()
    return str(target.relative_to(here) if target.is_relative_to(here) else target)
