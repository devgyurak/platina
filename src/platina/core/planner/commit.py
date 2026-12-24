"""The commit plan: the statements that write a use case's rows, in an order the database accepts
(design 8.3, 10.7). Pure: the same changes give the same plan.

A statement is data, one table and one shape of row; ``platina.sql`` turns it into SQL. Set
changes (#33) come before these statements, and events and the run result after them (#23, #22).
"""

import itertools
from collections import defaultdict
from collections.abc import Hashable, Sequence
from dataclasses import dataclass

from platina.core.changes.record import Record
from platina.core.changes.types import OpKind
from platina.core.errors import CommitCycle
from platina.core.planner.edges import Edges, edges
from platina.core.planner.order import Unordered, batches, cycle, tangled
from platina.core.planner.rows import DeleteRow, InsertRow, RowOp, UpdateRow, row_ops
from platina.core.schema.entities import ColumnInfo, EntityInfo, EntityMap


@dataclass(frozen=True, slots=True)
class InsertRows:
    """Rows of one table that give the same columns; the database fills the others."""

    entity: EntityInfo
    columns: tuple[ColumnInfo, ...]
    rows: tuple[tuple[object, ...], ...]


@dataclass(frozen=True, slots=True)
class UpdateRows:
    """Rows of one table that write the same columns in the same way. Each of ``rows`` is the key
    and a value per column; ``version`` is the column to increment."""

    entity: EntityInfo
    columns: tuple[tuple[ColumnInfo, OpKind], ...]
    version: str | None
    rows: tuple[tuple[object, ...], ...]


@dataclass(frozen=True, slots=True)
class DeleteFrom:
    """The rows of a table whose ``column`` is one of ``keys``."""

    entity: EntityInfo
    column: ColumnInfo
    keys: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class DeleteRows:
    """One statement over one or more tables (``WITH ... DELETE``): PostgreSQL checks a foreign
    key between them after the whole statement, so they need no order (ADR-0010)."""

    targets: tuple[DeleteFrom, ...]


type Statement = InsertRows | UpdateRows | DeleteRows


@dataclass(frozen=True, slots=True)
class CommitPlan:
    statements: tuple[Statement, ...]


def plan_commit(record: Record, entities: EntityMap, /) -> CommitPlan:
    """The statements of ``record``; a ``CommitCycle`` when no order of its rows keeps every
    foreign key and unique column valid."""
    ops = row_ops(record, entities)
    graph = edges(ops)
    # Deletes that point at each other are one statement; anything else in a cycle has no order.
    # The junctions of the graph stand for deletes, so they join the deletes they lie between.
    others = [(at,) for at, op in enumerate(ops) if not isinstance(op, DeleteRow)]
    deletes = sorted({*range(graph.size)} - {at for (at,) in others})
    units = sorted([*tangled(deletes, graph), *others])
    try:
        ordered = batches(units, graph, lambda unit: _signature(_ops_at(ops, unit)))
    except Unordered as unordered:
        # Deletes alone are never a cycle: they are one statement.
        path = cycle(unordered.left, {at for (at,) in others}, graph)
        raise _commit_cycle(ops, graph, path) from None
    found = [[op for unit in batch for op in _ops_at(ops, unit)] for batch in ordered]
    return CommitPlan(tuple(_statement(batch) for batch in found if batch))


def _ops_at(ops: Sequence[RowOp], unit: Sequence[int]) -> list[RowOp]:
    """The operations of ``unit``, without the junctions of the graph."""
    return [ops[at] for at in unit if at < len(ops)]


def _signature(unit: Sequence[RowOp]) -> Hashable | None:
    """What two units share when one statement can write both; ``None`` for no statement."""
    if not unit:
        return None
    match unit[0]:
        case InsertRow(info, new):
            return "insert", info.cls, tuple(new)
        case UpdateRow(info, _, writes):
            return "update", info.cls, tuple((write.column.name, write.kind) for write in writes)
        case DeleteRow():
            return "delete", frozenset(
                (op.info.cls, bool(op.owned)) for op in unit if isinstance(op, DeleteRow)
            )


def _statement(ops: Sequence[RowOp]) -> Statement:
    first = ops[0]
    match first:
        case InsertRow(info, new):
            columns = tuple(column for column in info.columns if column.name in new)
            return InsertRows(
                info,
                columns,
                tuple(
                    tuple(op.new[column.name] for column in columns)
                    for op in ops
                    if isinstance(op, InsertRow)
                ),
            )
        case UpdateRow(info, _, writes, version):
            return UpdateRows(
                info,
                tuple((write.column, write.kind) for write in writes),
                version,
                tuple(
                    (op.key, *(write.value for write in op.writes))
                    for op in ops
                    if isinstance(op, UpdateRow)
                ),
            )
        case DeleteRow():
            return _delete([op for op in ops if isinstance(op, DeleteRow)])


def _delete(ops: Sequence[DeleteRow]) -> DeleteRows:
    """The owned rows first, then the rows themselves, each table and column once."""
    keys: dict[tuple[type[object], str], list[object]] = defaultdict(list)
    tables: dict[tuple[type[object], str], tuple[EntityInfo, ColumnInfo]] = {}
    owned = [(table.info, table.column, op.key) for op in ops for table in op.owned]
    own = [(op.info, _key_column(op.info), op.key) for op in ops]
    for info, column, key in (*owned, *own):
        tables[info.cls, column.name] = (info, column)
        keys[info.cls, column.name].append(key)
    return DeleteRows(
        tuple(
            DeleteFrom(info, column, tuple(keys[target]))
            for target, (info, column) in tables.items()
        )
    )


def _key_column(info: EntityInfo) -> ColumnInfo:
    return next(column for column in info.columns if column.name == info.key)


def _commit_cycle(ops: Sequence[RowOp], graph: Edges, path: tuple[int, ...]) -> CommitCycle:
    # A junction carries its reason on the edge from or to the operation that is not a delete, and
    # says that a row nobody loaded may be in the way.
    steps: list[tuple[str, str]] = []
    before, reason, maybe = path[0], None, ""
    for at, after in itertools.pairwise(path):
        edge = graph.after[at][after]
        reason = edge if reason is None or not reason.column else reason
        if after >= len(ops):
            maybe = "; possible: the rows that a deleted root owns are not loaded"
            continue
        waits = f"{_label(ops[after])} for {_label(ops[before])}  ({reason}{maybe})"
        steps.append(("Waits", waits))
        before, reason, maybe = after, None, ""
    return CommitCycle(
        "the writes of this commit wait for each other, so no order keeps every constraint",
        entity=ops[path[0]].info.cls,
        hint="write one of the rows in another use case, or make the constraint DEFERRABLE "
        "INITIALLY DEFERRED",
        details=tuple(steps),
    )


def _label(op: RowOp) -> str:
    verb = {InsertRow: "insert", UpdateRow: "update", DeleteRow: "delete"}[type(op)]
    return f"{verb} {op.info.cls.__qualname__} {op.key}"
