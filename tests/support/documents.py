"""The Python examples of the documents, run in the order a reader meets them (#29).

An example whose first line names a file (``# shop/billing/entities.py``) is part of the shop:
what it defines stays for all later ones. Any other example sees the shop and leaves nothing
behind. If it declares something, the shop with it is sealed; if it runs something, it does so on
PostgreSQL; its ``test_*`` functions are called. After an example with projections the shop's ``pay``
runs, whose event they take, and the consumers of the asynchronous ones catch up. ``<!-- the names of tests.market -->`` before an example gives it the
entities and use cases of that package instead of the shop's.
"""

import ast
import asyncio
import inspect
import re
import sys
import textwrap
import types
from collections import Counter
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Final, NamedTuple
from unittest import SkipTest
from unittest.mock import ANY

from sybil import Example, Sybil
from sybil.parsers.markdown import CodeBlockParser, SkipParser

from platina import App, Ops, Usecase, projection
from platina.app.registry import SealedRegistry
from platina.codegen.packages import QueryPackage
from platina.codegen.render import rendered
from platina.core.model.processes import Process
from platina.core.model.projections import Projection
from platina.drivers.psycopg.describe import Described, describe
from platina.migrate import apply_internal_schema
from platina.migrate.tables import create_tables
from platina.testing import TestApp
from tests.market import models, usecases
from tests.support import documented
from tests.support.calling import Trace, call
from tests.support.database import fresh_database, server_dsn
from tests.support.schema import store

ROOT: Final = Path(__file__).parents[2]
SHOP: Final = "shop"
_FILE: Final = re.compile(r"# shop/\S+\.py\n")
_BLOCK: Final = re.compile(r"^( *)```python\n(.*?)^\1```$", re.DOTALL | re.MULTILINE)
_SQL: Final = re.compile(
    r"^```sql\n(-- shop/billing/queries/(\w+)\.sql\n.*?)^```$", re.DOTALL | re.MULTILINE
)
_ANY_SQL: Final = re.compile(r"^```sql\n(.*?)^```$", re.DOTALL | re.MULTILINE)
_COMMENT: Final = re.compile(r"^[ \t]*(<!--.*?-->)", re.DOTALL | re.MULTILINE)
_REASON: Final = re.compile(r'<!-- skip: next "([^"\n]+)" -->')
_BORROWED: Final = "<!-- the names of tests.market -->\n"


class Reader:
    """Goes through documents and keeps what they define."""

    def __init__(self, *, assumes_the_rest: bool = True) -> None:
        self.ran: Counter[str] = Counter()
        """How many examples of each document ran."""
        self.missed: list[str] = []
        """What the examples define and nothing evaluated."""
        self._trace = Trace()
        self._trees: list[tuple[str, ast.Module]] = []
        self._shop: dict[str, Any] = {"__name__": SHOP}
        if assumes_the_rest:
            assumed = Path(documented.__file__)
            exec(compile(assumed.read_text(), assumed, "exec"), self._shop)

    def read(self, name: str | Path) -> None:
        """Run every example of the document that is not marked as one that cannot run."""
        parsers = [CodeBlockParser("python", self._evaluate), SkipParser()]
        for example in Sybil(parsers=parsers).parse(ROOT / name).examples():
            with suppress(SkipTest), self._trace.watching(Path(name).name):
                example.evaluate()
        self.missed = [one for path, tree in self._trees for one in self._trace.missed(path, tree)]

    def _evaluate(self, example: Example) -> None:
        source = str(example.parsed)
        path = Path(example.path).name
        padded = "\n" * (example.line + example.parsed.line_offset) + source
        code = compile(padded, path, "exec", ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        self._trees.append((path, ast.parse(padded, path)))
        self.ran[path] += 1
        if _FILE.match(source):
            before = dict(self._shop)
            exec(code, self._shop)
            with _running(dict(self._shop), before, {}) as app:
                _call(app.seal(), self._shop, before)
            return
        names = dict(self._shop)
        if example.document.text[: example.region.start].rstrip(" ").endswith(_BORROWED):
            names |= vars(models) | vars(usecases)
        before = dict(names)
        queries = {name: text for text, name in _SQL.findall(example.document.text)}
        with _running(names, before, queries) as app:
            names |= {"app": app, "app_with_db": app, "sql": _GeneratedLater()}
            _finish(eval(code, names))
            _call(app.seal(), names, before)
            projections = [one for one in names.values() if isinstance(one, Projection)]
            if projections:
                wallet = names["wallets"].by_user(names["user_id"])
                order = names["Order"].ref(names["order_id"])
                app.run_sync(names["pay"].bind(order=order, wallet=wallet))
                if any(one.__platina_mode__ == "async" for one in projections):
                    app.catch_up_sync()
            if any(isinstance(one, Process) for one in names.values()):
                _pay(app, names)
            for name in sorted(names.keys() - before.keys()):
                if not name.startswith("test_"):
                    continue
                wanted = inspect.signature(names[name]).parameters
                given = {"snapshot": ANY, "app_with_db": app}
                _finish(names[name](**{one: given[one] for one in wanted}))


def _call(sealed: SealedRegistry, names: Mapping[str, Any], before: Mapping[str, Any]) -> None:
    """Call the use cases that an example declares."""
    refusals = tuple(
        one
        for one in names.values()
        if isinstance(one, type) and issubclass(one, Exception) and one.__module__ == SHOP
    )
    for name, one in names.items():
        if isinstance(one, Usecase) and before.get(name) is not one and not _is_stub(one):
            call(sealed.usecases[f"{SHOP}.{name}"], refusals)


def _pay(app: Any, names: Mapping[str, Any]) -> None:
    """Request a payment that is approved and one that is not, and do the jobs."""
    order = names["Order"].ref(names["order_id"])
    app.provide(names["PgClient"], names["PgClient"])
    for amount in (1000, 0):
        app.run_sync(names["request_payment"].bind(order=order, amount=amount))
    asyncio.run(app.catch_up())
    ran = [one.usecase.rpartition(".")[2] for one in app.stats.reports if one.error is None]
    assert ran[-2:] == ["confirm_payment", "cancel_order"]


def _is_stub(usecase: Usecase[Any]) -> bool:
    """Whether the body is only ``...``: the example is about the options."""
    code = inspect.unwrap(usecase).__code__
    return not code.co_names and code.co_consts == (None,)


class _Opened(NamedTuple):
    app: TestApp
    dsn: str


class _Shop:
    """The app of one example, made of its names when the example first asks for it: an example
    declares its use cases before it runs them."""

    def __init__(
        self, names: dict[str, Any], before: dict[str, Any], opened: Callable[[], str]
    ) -> None:
        self._names = names
        self._before = before
        self._opened = opened
        self._app: _Opened | None = None

    def seal(self) -> SealedRegistry:
        return self._declared().seal()

    def _declared(self) -> App:
        if self._names.get("Order") is models.Order:
            return App(dsn="", modules=["tests.market"])
        module = types.ModuleType(SHOP)
        vars(module).update(self._names)
        # A read model without a projection is a SealError: the shop's are left out until an example
        # has one, and a class that an example declares gets one that writes nothing.
        projected = {
            one.__platina_into__ for one in self._names.values() if isinstance(one, Projection)
        }
        for name in self._names.get("READ_MODELS", ()):
            if self._names[name] in projected:
                continue
            if self._names[name] is self._before[name]:
                delattr(module, name)
            else:
                vars(module)["no_writes"] = _no_writes(self._names[name], self._names["OrderPaid"])
        sys.modules[SHOP] = module
        return App(dsn="", modules=[SHOP])

    def generated(self, package: QueryPackage) -> str:
        """The module that ``platina gen`` writes for ``package``."""
        entities = self.seal().entities
        queries = package.queries()
        texts = [one.numbered() for one in queries]
        found = describe(self._opened_app().dsn, texts, [one.table for one in entities.entities])
        described = [one for one in found if isinstance(one, Described)]
        return rendered(package, list(zip(queries, described, strict=True)), entities)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._opened_app().app, name)

    def _opened_app(self) -> _Opened:
        if self._app is None:
            declared, dsn = self._declared(), self._opened()
            entities = declared.seal().entities
            create_tables(dsn, entities)
            apply_internal_schema(dsn)
            order, values = self._names["an_order"]()
            rows = {**self._names["rows"], order: [values]}
            store(dsn, entities, {cls: dict(enumerate(some)) for cls, some in rows.items()})
            self._app = _Opened(TestApp(declared, dsn), dsn)
        return self._app


def _no_writes(target: Any, event: Any) -> Projection[Any, Any]:
    def no_writes(e: Any) -> Any:
        return ()

    no_writes.__module__, no_writes.__qualname__ = SHOP, "no_writes"
    no_writes.__annotations__ = {"e": event, "return": Ops[target]}
    return projection(on=event, into=target, key=event.user_id)(no_writes)


class _Generated(types.ModuleType):
    """``shop.billing.generated``, whose ``sql`` is made of the document's ``.sql`` files when an
    example imports it."""

    def __init__(self, app: _Shop, queries: dict[str, str]) -> None:
        super().__init__("shop.billing.generated")
        self._app = app
        self._queries = queries

    def __getattr__(self, name: str) -> types.ModuleType:
        if name != "sql":
            raise AttributeError(name)
        with TemporaryDirectory() as folder:
            package = QueryPackage("shop.billing", Path(folder))
            (package.folder / "queries").mkdir()
            for query, text in self._queries.items():
                (package.folder / f"queries/{query}.sql").write_text(text)
            text = self._app.generated(package)
        self.sql = types.ModuleType(f"{self.__name__}.sql")
        sys.modules[self.sql.__name__] = self.sql
        exec(compile(text, self.sql.__name__, "exec"), vars(self.sql))
        return self.sql


class _GeneratedLater:
    """``sql`` in an example that does not show its import."""

    def __getattr__(self, name: str) -> Any:
        return getattr(sys.modules["shop.billing.generated"].sql, name)


@contextmanager
def _running(
    names: dict[str, Any], before: dict[str, Any], queries: dict[str, str]
) -> Generator[_Shop]:
    databases: list[Any] = []

    def opened() -> str:
        databases.append(fresh_database(server_dsn()))
        return databases[-1].__enter__()

    shop = _Shop(names, before, opened)
    generated = _Generated(shop, queries)
    packages = {name: types.ModuleType(name) for name in (SHOP, "shop.billing")}
    imported = dict(sys.modules)
    sys.modules.update(packages | {generated.__name__: generated})
    try:
        yield shop
    finally:
        for one in databases:
            one.__exit__(None, None, None)
        for name in (*packages, generated.__name__, f"{generated.__name__}.sql"):
            sys.modules.pop(name, None)
        sys.modules.update({name: imported[name] for name in packages if name in imported})


def _finish(result: object) -> None:
    if inspect.iscoroutine(result):
        asyncio.run(result)


def read(*names: str) -> Reader:
    """The documents, one after the other: a later one sees the shop of the earlier ones."""
    reader = Reader()
    for name in names:
        reader.read(name)
    return reader


def shop_of(name: str | Path) -> str:
    """Only the examples of a document that are part of its shop, and run."""
    text = (ROOT / name).read_text()
    found = [
        one
        for one in _BLOCK.finditer(text)
        if _FILE.match(one[2]) and not text[: one.start()].endswith('" -->\n')
    ]
    return "\n".join(f"{one[0]}\n" for one in found)


def codes(name: str | Path) -> list[str]:
    """What each Python example of a document does: its syntax tree, without comments and without
    texts of several words, which a translation translates. SQL and names stay. Then its SQL, whose
    comments a translation translates."""
    text = (ROOT / name).read_text()
    python = [_code(ast.parse(textwrap.dedent(one))) for _, one in _BLOCK.findall(text)]
    return python + [re.sub(r" *-- (?!name:|shop/).*", "", one) for one in _ANY_SQL.findall(text)]


def _code(tree: ast.Module) -> str:
    sql = {
        id(part)
        for node in ast.walk(tree)
        if isinstance(node, ast.TemplateStr)
        for part in ast.walk(node)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in sql:
            node.value = "" if " " in node.value else node.value
    return ast.dump(tree, indent=1)


def reasons(name: str | Path) -> list[str]:
    """Why each example that is marked as one that cannot run cannot. A mark without a reason is an
    ``AssertionError``."""
    comments = _COMMENT.findall((ROOT / name).read_text())
    # Sybil obeys more spellings than this one, so every comment that could be a mark is looked at.
    found = [(one, _REASON.fullmatch(one)) for one in comments if "skip" in one.lower()]
    bare = [mark for mark, reason in found if reason is None]
    assert not bare, f"these marks of {name} give no reason: {bare}"
    return [reason[1] for _, reason in found if reason is not None]


def each_without(texts: list[str], pattern: str) -> list[str]:
    """Those of ``texts`` in which ``pattern`` is not found."""
    return [one for one in texts if re.search(pattern, one) is None]
