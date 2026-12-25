"""``app.query(...)`` and ``app.read(...)``: the query path (design 4.6, 4.9)."""

import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any, Literal, TypeIs, cast

import anyio

from platina.core.engine.commands import Command, Reply
from platina.core.engine.reading import NoRows, ReadQuery, run_query
from platina.core.errors import UsageError
from platina.core.model.queries import Query
from platina.core.plan.options import ReadLevel
from platina.runners import AsyncHeldSession, SyncHeldSession
from platina.sql.dialects.postgresql.compiler import PostgresCompiler

type Consistency = Literal["snapshot", "serializable"]
"""What the queries of one ``app.read(...)`` see: one moment, or one that a serial order of the
commands passes through."""


class Reader:
    """The queries of one ``async with app.read(...) as r:`` block."""

    def __init__(self, held: AsyncHeldSession, reads: Reads) -> None:
        self._held = held
        self._reads = reads
        self._turn = anyio.Lock()

    async def query[R](self, query: Query[R], /) -> list[R]:
        """The rows of ``query``, of the moment the first query of the block saw."""
        ready = self._reads.prepared(query)
        async with self._turn:
            with self._reads.engine(ready) as engine:
                return cast("list[R]", await self._held.run(engine, ready.name))


class SyncReader:
    """The queries of one ``with app.read_sync(...) as r:`` block."""

    def __init__(self, held: SyncHeldSession, reads: Reads) -> None:
        self._held = held
        self._reads = reads
        self._turn = threading.Lock()

    def query[R](self, query: Query[R], /) -> list[R]:
        """The rows of ``query``, of the moment the first query of the block saw."""
        ready = self._reads.prepared(query)
        with self._turn, self._reads.engine(ready) as engine:
            return cast("list[R]", self._held.run(engine, ready.name))


class Reads:
    """The transaction of a reader: it begins with the first query, and ends with the block or
    with the first failure, after which PostgreSQL runs nothing more in it."""

    def __init__(
        self, compiler: PostgresCompiler, consistency: Consistency, budget: timedelta | None
    ) -> None:
        self._compiler = compiler
        self._begin: ReadLevel | None = _level(consistency)
        self._budget = budget
        self._over = False

    def prepared(self, query: Query[Any], /) -> ReadQuery:
        return prepared(query, self._compiler)

    @contextmanager
    def engine(self, query: ReadQuery, /) -> Generator[Generator[Command, Reply, list[object]]]:
        if self._over:
            raise UsageError(
                "the read is over: its block ended, or an earlier query of it failed",
                usecase=query.name,
                hint="begin another with `app.read(...)`; its queries see a later moment",
            )
        begin, self._begin = self._begin, None
        try:
            yield run_query(query, self._compiler, begin=begin, commit=False, budget=self._budget)
        except BaseException as error:
            # Rows that do not fit their class leave the transaction as it was.
            self._over = not isinstance(error, UsageError) or isinstance(error, NoRows)
            raise

    def end(self) -> None:
        self._over = True


def prepared(query: Query[Any], compiler: PostgresCompiler, /) -> ReadQuery:
    """The query, checked and compiled."""
    if not _is_query(query):
        raise UsageError(
            f"app.query was given {type(query).__qualname__}, not a query",
            hint="pass what a @query method, `select(...)`, `raw(...)` or a generated function "
            "returns",
        )
    shape, node = query.__platina_query__()
    try:
        statement = compiler.read(node)
    except KeyError as error:
        raise UsageError(
            f"the query reads {error.args[0]}, which is not an entity of this app",
            usecase=query.name,
            hint="list its module, or a package above it, in `App(modules=[...])`",
        ) from error
    return ReadQuery(query.name, shape, statement)


# Takes ``object`` on purpose: it guards callers the types did not stop.
def _is_query(value: object) -> TypeIs[Query[Any]]:
    return isinstance(value, Query)


def _level(consistency: object) -> ReadLevel:
    if consistency == "snapshot":
        return "snapshot"
    if consistency == "serializable":
        return "serializable"
    raise UsageError(
        f"app.read(consistency={consistency!r}) is not a consistency of a read",
        hint='"snapshot" (REPEATABLE READ) or "serializable" (it waits for a moment that a '
        "serial order of the commands passes through); for one query, `app.query(...)`",
    )
