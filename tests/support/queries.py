"""Queries of the market, run both ways, and the text they compile to (#24)."""

import threading
from collections.abc import Callable, Sequence
from datetime import timedelta
from string.templatelib import Interpolation, Template
from typing import Any, Final, Literal, cast

import anyio
import anyio.to_thread
import psycopg

from platina import App, Col, Entity, Id, Query, dto, pk, select
from platina.app.reading import Consistency
from platina.core.engine.commands import Pipeline, Reply
from platina.core.engine.dialect import CompiledSQL
from platina.core.engine.reading import ReadQuery, run_query
from platina.core.plan.options import ReadLevel
from platina.core.plan.queries import RowShape
from platina.core.schema.entities import EntityMap
from platina.sql.dialects.postgresql.compiler import PostgresCompiler
from tests.market.models import Order
from tests.support.commits import key
from tests.support.market import Market

type Variant = Literal["async", "sync"]


def rows(market: Market, variant: Variant, query: Query[Any], **options: str) -> list[Any]:
    """The rows of one query, through ``app.query`` or ``app.query_sync``."""

    async def run() -> list[Any]:
        async with market.app:
            return await market.app.query(query, **options)

    if variant == "async":
        return anyio.run(run)
    with market.app:
        return market.app.query_sync(query, **options)


def read(
    market: Market,
    variant: Variant,
    *queries: Query[Any],
    consistency: Consistency = "snapshot",
    between: Callable[[], None] = lambda: None,
    **options: str,
) -> list[list[Any] | Exception]:
    """What each query of one ``app.read`` block gave or raised; ``between`` runs after each."""
    found: list[list[Any] | Exception] = []

    async def run() -> None:
        async with market.app, market.app.read(consistency=consistency, **options) as reader:
            for one in queries:
                try:
                    found.append(await reader.query(one))
                except Exception as error:
                    found.append(error)
                between()

    if variant == "async":
        anyio.run(run)
        return found
    with market.app, market.app.read_sync(consistency=consistency, **options) as reader:
        for one in queries:
            try:
                found.append(reader.query(one))
            except Exception as error:
                found.append(error)
            between()
    return found


def read_together(market: Market, query: Query[Any], times: int) -> list[list[Any]]:
    """One block whose queries start at the same time."""
    found: list[list[Any]] = []

    async def run() -> None:
        async with market.app, market.app.read(consistency="snapshot") as reader:

            async def one() -> None:
                found.append(await reader.query(query))

            async with anyio.create_task_group() as group:
                for _ in range(times):
                    group.start_soon(one)

    anyio.run(run)
    return found


def read_during(
    market: Market, variant: Variant, first: Query[Any], second: Query[Any]
) -> list[list[Any] | Exception]:
    """What two queries of one block gave or raised, the second started while the server runs the
    first."""
    found: list[list[Any] | Exception] = [[], []]

    async def run() -> None:
        async with market.app, market.app.read(consistency="snapshot") as reader:

            async def one(at: int, query: Query[Any]) -> None:
                try:
                    found[at] = await reader.query(query)
                except Exception as error:
                    found[at] = error

            async with anyio.create_task_group() as group:
                group.start_soon(one, 0, first)
                await anyio.to_thread.run_sync(market.wait_for_a_running_query)
                group.start_soon(one, 1, second)

    if variant == "async":
        anyio.run(run)
        return found
    with market.app, market.app.read_sync(consistency="snapshot") as reader:

        def one(at: int, query: Query[Any]) -> None:
            try:
                found[at] = reader.query(query)
            except Exception as error:
                found[at] = error

        other = threading.Thread(target=one, args=(0, first))
        other.start()
        market.wait_for_a_running_query()
        one(1, second)
        other.join()
    return found


def reader_after_its_block(market: Market) -> Any:
    with market.app, market.app.read_sync(consistency="snapshot") as reader:
        pass
    return reader


def compiled(query: Query[Any]) -> CompiledSQL:
    """The statement of a query over the market."""
    app = App(dsn="", modules=["tests.market"])
    _, node = query.__platina_query__()
    return PostgresCompiler(app.seal().entities).read(node)


def ready(shape: RowShape, statement: CompiledSQL) -> ReadQuery:
    return ReadQuery("shop.orders", shape, statement)


DIALECT: Final = PostgresCompiler(EntityMap(()))


def asked(
    query: ReadQuery, *, begin: ReadLevel | None, commit: bool, budget: timedelta | None
) -> Pipeline:
    """The one command of the engine."""
    engine = run_query(query, DIALECT, begin=begin, commit=commit, budget=budget)
    try:
        command = next(engine)
        assert isinstance(command, Pipeline)
        return command
    finally:
        engine.close()


def answered(query: ReadQuery, reply: Reply, *, budget: timedelta | None = None) -> list[object]:
    """What a query of its own gives for ``reply``."""
    engine = run_query(query, DIALECT, begin="statement", commit=True, budget=budget)
    next(engine)
    try:
        engine.send(reply)
    except StopIteration as stop:
        rows: list[object] = stop.value
        return rows
    raise AssertionError("the engine asks for one round trip")


def template(text: str, value: object, conversion: Any = None, spec: str = "") -> Template:
    """``t"{text}{value}"`` with a conversion that a checker would refuse to write."""
    return Template(text, Interpolation(value, "value", conversion, spec))


def order(number: int) -> Id[Order]:
    return cast("Id[Order]", key(number))


def count_of(dsn: str, table: Literal["orders", "items"]) -> int:
    statement: Any = f"SELECT count(*) FROM {table}"
    with psycopg.connect(dsn) as conn:
        row = conn.execute(statement).fetchone()
    assert row is not None
    return int(row[0])


def names(errors: Sequence[object]) -> list[str]:
    return [type(one).__name__ for one in errors]


def begun(sent: Sequence[Sequence[str]]) -> int:
    """How many transactions the round trips began."""
    return sum(statement.startswith("BEGIN") for one in sent for statement in one)


def assign(instance: Any, name: str, value: object) -> None:
    """``instance.name = value``, which the type checkers refuse to write."""
    setattr(instance, name, value)


def begin_read(app: App, consistency: Any) -> None:
    """Enter and leave a read without a query."""
    with app.read_sync(consistency=consistency):
        pass


def stranger_query() -> Query[Any]:
    """A query of an entity that is in no app."""

    class Stray(Entity, table="stray"):
        id: Col[int] = pk(generated="identity")

    @dto
    class StrayRow:
        id: int

    return select(StrayRow, id=Stray.id)
