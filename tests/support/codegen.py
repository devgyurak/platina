"""``.sql`` files and what ``platina gen`` makes of them (#24)."""

import ast
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, cast
from uuid import uuid4

import pytest
from psycopg.conninfo import conninfo_to_dict

from platina.app.registry import seal_modules
from platina.codegen.packages import QueryPackage, query_packages
from platina.codegen.render import rendered
from platina.codegen.source import Sql, queries_of
from platina.core.schema.entities import EntityMap
from platina.drivers.psycopg.describe import Described, DescribedColumn, DescribedType, describe
from platina.migrate.scratch import migrated_database
from tests.support.database import databases
from tests.support.migrations import platina, write_project

INT: Final = DescribedType(20, "bigint", enum=False, array=False)
TEXT: Final = DescribedType(25, "text", enum=False, array=False)
JSON: Final = DescribedType(3802, "jsonb", enum=False, array=False)
MOOD: Final = DescribedType(90001, "mood", enum=True, array=False)
LOCAL: Final = DescribedType(1114, "timestamp without time zone", enum=False, array=False)
INTS: Final = DescribedType(20, "bigint[]", enum=False, array=True)

SHOP: Final = """
import enum

from platina import Col, Entity, Id, pk


class Status(enum.StrEnum):
    OPEN = "open"


class Order(Entity, table="orders"):
    id: Col[Id[Order]] = pk()
    status: Col[Status]
    n: Col[int]
"""
QUERIES: Final = """
-- name: open_orders
-- not null: id, status
SELECT id, status, n FROM orders WHERE n > :least
"""
REPOSITORY: Final = """
from platina import Query, Repository, query
from shop.generated import sql
from shop.generated.sql import OpenOrdersRow
from shop.models import Order


class OrderRepo(Repository[Order]):
    @query
    def open(self) -> Query[OpenOrdersRow]:
        return sql.open_orders(least=0)
"""


def package_with(folder: Path, monkeypatch: pytest.MonkeyPatch, *files: str) -> str:
    """The name of a new package that can be imported and has these empty files."""
    name = f"shop_{uuid4().hex}"
    for one in ("__init__.py", "billing/__init__.py", *files):
        file = folder / name / one
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
    monkeypatch.syspath_prepend(str(folder))
    return name


def names_of(packages: Sequence[QueryPackage], name: str) -> list[str]:
    """Their names, with ``{0}`` for the package ``name``."""
    return [one.name.replace(name, "{0}", 1) for one in packages]


def parsed(folder: Path, text: str, *, name: str = "a.sql") -> list[Sql]:
    """The queries of a file with ``text``."""
    file = folder / name
    file.write_text(text, encoding="utf-8")
    return queries_of(file)


def generated(
    folder: Path,
    sql: str,
    columns: Mapping[str, DescribedType],
    parameters: Sequence[DescribedType] = (),
    *,
    name: str = "a.sql",
) -> str:
    """The module for one query that the database described so."""
    (one,) = parsed(folder, f"-- name: q\n{sql}", name=name)
    made = tuple(DescribedColumn(name, of, None) for name, of in columns.items())
    package = QueryPackage("shop", folder)
    return rendered(package, [(one, Described(tuple(parameters), made))], EntityMap(()))


def twice(folder: Path, column: DescribedType) -> str:
    """The module for a query with two columns of one name."""
    (one,) = parsed(folder, "-- name: q\nSELECT 1 AS n, 2 AS n")
    made = (DescribedColumn("n", column, None),) * 2
    return rendered(QueryPackage("shop", folder), [(one, Described((), made))], EntityMap(()))


def constants(module: str) -> list[object]:
    """Every constant of the source ``module``, the texts of its t-strings among them."""
    return [node.value for node in ast.walk(ast.parse(module)) if isinstance(node, ast.Constant)]


def market_entities() -> EntityMap:
    return seal_modules(["tests.market"]).entities


def write_shop(folder: Path, *, repository: bool = True) -> Path:
    """A project with one query, whose app imports the module that is to be generated."""
    write_project(folder, SHOP)
    files = {
        "shop/app.py": 'from platina import App\n\napp = App(dsn="", modules=["shop"])\n',
        "shop/queries/orders.sql": QUERIES,
    }
    if repository:
        files["shop/orders.py"] = REPOSITORY
    for name, text in files.items():
        file = folder / name
        file.parent.mkdir(exist_ok=True)
        file.write_text(text)
    return folder / "shop/generated/sql.py"


def edit(file: Path, old: str, new: str) -> None:
    text = file.read_text()
    assert text.count(old) == 1, f"{old!r} is there {text.count(old)} times"
    file.write_text(text.replace(old, new))


def committed_module() -> str:
    """The generated module of ``tests.market`` in the repository."""
    (package,) = query_packages(["tests.market"])
    return package.target.read_text(encoding="utf-8")


def described_module(dsn: str) -> str:
    """The module that ``platina gen`` would write for ``tests.market``."""
    (package,) = query_packages(["tests.market"])
    entities = market_entities()
    queries = package.queries()
    found = describe(
        dsn, [one.numbered() for one in queries], [one.table for one in entities.entities]
    )
    described = [one for one in found if isinstance(one, Described)]
    return rendered(package, [*zip(queries, described, strict=True)], entities)


def write_project_with(folder: Path, entities: str, sql: str) -> Path:
    """A project with one query, and where its module goes."""
    write_project(folder, entities)
    (folder / "shop/app.py").write_text(
        "import os\n\nfrom platina import App\n\n"
        'app = App(dsn=os.environ.get("SHOP_DSN", ""), modules=["shop"])\n'
    )
    (folder / "shop/queries").mkdir()
    (folder / "shop/queries/a.sql").write_text(f"-- name: q\n{sql}\n")
    return folder / "shop/generated/sql.py"


def rows_of_one_query(
    folder: Path, dsn: str, entities: str, sql: str, given: Mapping[str, object]
) -> list[tuple[object, ...]]:
    """Generate the module of a project with one query, and run its function in a program."""
    write_project_with(folder, entities, sql)
    made = platina(folder, dsn, "gen", "--existing")
    assert made.returncode == 0, made.stderr
    program = (
        "import dataclasses\nfrom shop.app import app\nfrom shop.generated import sql\napp.seal()\n"
        f"with app:\n    print([dataclasses.astuple(one) for one in app.query_sync(sql.q(**{dict(given)!r}))])"
    )
    done = subprocess.run(
        [sys.executable, "-c", program],
        cwd=folder,
        env={**os.environ, "SHOP_DSN": dsn},
        capture_output=True,
        text=True,
        check=True,
    )
    return cast("list[tuple[object, ...]]", ast.literal_eval(done.stdout))


def described_types(dsn: str, query: str) -> tuple[list[tuple[str, bool, bool]], list[str]]:
    """The name of the type of each parameter of ``query``, whether it is an enum and whether an
    array; and the name of the type of each column."""
    (found,) = describe(dsn, [query], [])
    assert isinstance(found, Described), found
    return (
        [(one.name, one.enum, one.array) for one in found.parameters],
        [one.type.name for one in found.columns],
    )


def scratch_databases(
    dsn: str, entities: EntityMap, folder: Path, problem: type[Exception] | None
) -> tuple[list[str], list[str]]:
    """The database that ``platina gen`` makes, while it is used and after it; ``problem`` ends
    its use."""
    name, during = "", list[str]()
    try:
        with migrated_database(dsn, entities, folder) as scratch:
            name = str(conninfo_to_dict(scratch)["dbname"])
            during = databases(dsn, name)
            if problem is not None:
                raise problem
    except KeyError:
        pass
    return during, databases(dsn, name)
