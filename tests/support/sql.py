"""What the PostgreSQL compiler makes of the shop of ``tests/support/loads.py`` (#16).

``reads(...)`` compiles the first stage of a use case's loads, or the second with the refs its
``Load.after`` functions gave.
"""

import re
import types
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from platina import Col, Entity, Id, column, embedded, pk, value
from platina.core.changes.types import RowSet
from platina.core.engine.dialect import CompiledSQL
from platina.core.expr.nodes import Node
from platina.core.expr.refs import ColumnRef
from platina.core.expr.selects import SelectRows
from platina.core.model.registry import collect
from platina.core.model.seal import seal_entities
from platina.core.model.seal_usecases import seal_usecases
from platina.core.plan.load_plan import LoadPlan
from platina.core.plan.selects import LoadSelect, stage_selects
from platina.core.planner.commit import CommitPlan, DeleteFrom, DeleteRows, UpdateRows
from platina.core.schema.entities import ColumnInfo, EntityInfo, EntityMap
from platina.core.snapshot.storage import RefRow
from platina.drivers.interface import (
    Completed,
    Reply,
    SessionSource,
    Statement,
    StatementResult,
    UnreadableRows,
)
from platina.sql.compiler.text import Slots
from platina.sql.dialects.postgresql.compiler import PostgresCompiler
from tests.support.commits import SEALED, key
from tests.support.loads import ACT, shop
from tests.support.seal import seal_classes
from tests.support.statements import BEGIN, COMMIT

type Refs = Mapping[str, Sequence[tuple[str, object]]]
"""For each parameter, the column and value of each row it names."""


@dataclass(frozen=True)
class Shop:
    """A sealed shop with one use case."""

    module: types.ModuleType
    entities: EntityMap
    plan: LoadPlan
    compiler: PostgresCompiler

    def selects_of(self, row_set: RowSet[Any], parameter: str) -> tuple[LoadSelect, ...]:
        """The statements of stage 2, whose only load is ``parameter``."""
        return stage_selects(self.plan.stages[1], {parameter: row_set}, self.entities)

    def selects(self, refs: Refs, *, stage: int = 1) -> tuple[LoadSelect, ...]:
        loads = self.plan.stages[stage - 1]
        classes = {load.parameter: load.entity for load in loads}
        given = {
            name: tuple(RefRow(ColumnRef(classes[name], column), value) for column, value in rows)
            for name, rows in refs.items()
        }
        return stage_selects(loads, given, self.entities)


def row_set_reads(row_set: str, load: str = "") -> dict[str, CompiledSQL]:
    """Each statement of a ``Load.after`` that returns ``row_set``, as in :func:`reads`."""
    sealed = sealed_shop(
        "order: Order, rows: Annotated[Sequence[Item], LOAD] = INJECTED",
        before=f"def rows_of(order: Order) -> RowSet[Item]:\n    return {row_set}\n\n"
        f"LOAD = Load.after(rows_of){load}",
    )
    vars(sealed.module)["key"] = key
    selects = sealed.selects_of(sealed.module.rows_of(None), "rows")
    return {filled(one): _short(sealed, sealed.compiler.read(one.node)) for one in selects}


def sealed_shop(parameters: str, **given: Any) -> Shop:
    module = shop(parameters, **given)
    registry = collect([module])
    entities = seal_entities(registry)
    plan = seal_usecases(registry, entities)[ACT].loads
    return Shop(module, entities, plan, PostgresCompiler(entities))


def reads(parameters: str, refs: Refs, *, stage: int = 1, **given: Any) -> dict[str, CompiledSQL]:
    """Each statement of a stage, by what it fills: ``order``, ``order.items``. The columns a
    row is made of are written ``*``."""
    sealed = sealed_shop(parameters, **given)
    return {
        filled(one): _short(sealed, sealed.compiler.read(one.node))
        for one in sealed.selects(refs, stage=stage)
    }


def _short(sealed: Shop, compiled: CompiledSQL) -> CompiledSQL:
    sql = compiled.sql
    for info in sealed.entities.entities:
        for alias, source in (("t", rf'found|"{info.table}"'), ("m", '"orders"')):
            columns = re.escape(sealed.compiler.columns(info, alias))
            sql = re.sub(rf"\b{columns}(?= FROM ({source}))", f"{alias}.*", sql)
    return CompiledSQL(sql, compiled.params)


# --------------------------------------------------------------------------- odd names and values


@value
class Size:
    width: Col[float]


class Odd(Entity, table='say "50%"'):
    """Names that need quoting, and one column for each way a value is bound."""

    id: Col[Id[Odd]] = pk()
    select: Col[str] = column(length=5)
    Select: Col[int]
    ratio: Col[float]
    size: Col[Size] = embedded(prefix="%_")


class Counter(Entity, table="counters"):
    """A row that gives no column: the database fills its only one."""

    id: Col[int] = pk(generated="identity")


ODD: Final[EntityMap] = seal_classes(Odd, Counter, Size)


class GreedyCompiler(PostgresCompiler):
    """Takes one value more than a statement has."""

    def select(self, node: Node, slots: Slots, /) -> str:
        slots.take(str)
        return super().select(node, slots)


def odd_compiler() -> PostgresCompiler:
    return PostgresCompiler(ODD)


def condition(node: Node) -> CompiledSQL:
    """``node`` as the condition of a statement over ``Odd``, without the rest of the text."""
    compiled = odd_compiler().read(SelectRows(Odd, node, ()))
    return CompiledSQL(compiled.sql.partition(" WHERE ")[2], compiled.params)


# --------------------------------------------------------------------------- commit plans


def shop_compiler() -> PostgresCompiler:
    """For the entities of ``tests/support/commits.py``."""
    return PostgresCompiler(SEALED)


def compiled_plan(planned: CommitPlan) -> list[CompiledSQL]:
    compiler = shop_compiler()
    return [compiler.write(statement) for statement in planned.statements]


def committed(source: SessionSource, statements: Sequence[Statement]) -> Reply:
    """The reply to ``statements`` in one SERIALIZABLE transaction and one round trip."""
    with source.session() as session:
        return session.pipeline([BEGIN, *statements, COMMIT])


def loaded(source: SessionSource, shop: Shop, refs: Refs, *, stage: int = 1) -> dict[str, Any]:
    """The rows each statement of a stage gives, by what it fills."""
    selects = shop.selects(refs, stage=stage)
    reply = committed(source, [shop.compiler.read(one.node) for one in selects])
    assert isinstance(reply, Completed), reply
    return {
        filled(one): list(rows_of(result))
        for one, result in zip(selects, reply.results[1:-1], strict=True)
    }


def filled(one: LoadSelect) -> str:
    return ".".join((one.parameter, *(load.relation.name for load in one.path)))


def rows_of(result: StatementResult) -> tuple[tuple[object, ...], ...]:
    assert not isinstance(result.rows, UnreadableRows), result
    return result.rows


# --------------------------------------------------------------------------- statements by hand


def part(cls: type[object], *names: str) -> tuple[EntityInfo, tuple[ColumnInfo, ...]]:
    info = SEALED.entity(cls)
    return info, tuple(info.column(name) for name in names)


def deleted(cls: type[object], name: str) -> DeleteRows:
    info, (column_info,) = part(cls, name)
    return DeleteRows((DeleteFrom(info, column_info, (1,)),))


def updated(cls: type[object], name: str, version: str | None) -> UpdateRows:
    info, (column_info,) = part(cls, name)
    return UpdateRows(info, ((column_info, "to"),), version, ((1, 2),))
