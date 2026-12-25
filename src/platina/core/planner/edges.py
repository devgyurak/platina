"""Which row operation has to run before which (design 8.3, 10.7).

A foreign key orders the insert of a row before what points to it, and what stops pointing to a
row before its delete. A unique column orders what frees a value before what takes it. The rows
that a deleted root owns may not be loaded, so an operation that could meet one of them is ordered
by its table alone (ADR-0010 proposal 6).
"""

import types
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from platina.core.planner.rows import DeleteRow, InsertRow, RowOp, UpdateRow
from platina.core.schema.entities import ColumnInfo, EntityInfo
from platina.core.snapshot.storage import UNSET

type _RowKey = tuple[type[object], object]
type _Held = tuple[type[object], str, object]
"""A value of a unique column."""


@dataclass(frozen=True, slots=True)
class Reason:
    """The constraint behind an edge."""

    kind: str
    entity: type[object]
    column: str

    def __str__(self) -> str:
        return f"{self.kind} {self.entity.__qualname__}.{self.column}"


_NO_EDGES: Mapping[int, Reason] = types.MappingProxyType({})
_NOTHING: Mapping[str, object] = types.MappingProxyType({})


@dataclass(frozen=True, slots=True)
class Edges:
    """For each position, the ones that have to run after it, and why; ``size`` counts the
    operations and the junctions."""

    after: Mapping[int, Mapping[int, Reason]]
    size: int

    def following(self, at: int, /) -> Mapping[int, Reason]:
        return self.after.get(at, _NO_EDGES)


def edges(ops: Sequence[RowOp], /) -> Edges:
    """The edges between ``ops``. A position past the last operation is a junction: "every delete
    that may take a row of this class", so that ``n`` operations and ``m`` deletes that meet only
    through unloaded rows need ``n + m`` edges, not ``n * m``."""
    graph = _Graph(ops)
    return Edges(graph.edges, graph.size)


class _Graph:
    def __init__(self, ops: Sequence[RowOp]) -> None:
        self.edges: dict[int, dict[int, Reason]] = defaultdict(dict)
        self._ops = ops
        self._inserted: dict[_RowKey, int] = {}
        self._deleted: dict[_RowKey, int] = {}
        self._naming: dict[type[object], list[int]] = defaultdict(list)
        """The deletes of a row of a class."""
        self._owning: dict[type[object], list[int]] = defaultdict(list)
        """The deletes that take every row a root owns, by the class of those rows."""
        self._freed: dict[_Held, int] = {}
        self._named: set[_RowKey] = set()
        """The rows an update or a delete names. The root of such a row stays: writing a child of
        a root that is deleted is refused or dropped before a commit is planned."""
        self._junctions: dict[tuple[str, type[object]], int] = {}
        for at, op in enumerate(ops):
            self._note(at, op)
        for at, op in enumerate(ops):
            self._order(at, op)

    def _note(self, at: int, op: RowOp) -> None:
        cls = op.info.cls
        if isinstance(op, InsertRow):
            self._inserted[cls, op.key] = at
            return
        if isinstance(op, DeleteRow):
            self._deleted[cls, op.key] = at
            self._naming[cls].append(at)
            for table in op.owned:
                self._owning[table.info.cls].append(at)
        for column, value in _lost(op):
            if column.unique:
                self._freed[cls, column.name, value] = at
        self._named.add((cls, op.key))

    def _order(self, at: int, op: RowOp) -> None:
        for column, value in _gained(op):
            target = column.references
            if target is not None and (target, value) in self._inserted:
                self._add(self._inserted[target, value], at, _reason("foreign key", op, column))
            if column.unique:
                freed = self._freed.get((op.info.cls, column.name, value))
                reason = _reason("unique", op, column)
                if freed is not None:
                    # A value one operation frees is not also in a row that is not loaded.
                    self._add(freed, at, reason)
                elif self._owning[op.info.cls]:
                    self._add(self._after_owning(op.info.cls), at, reason)
        for column, value in _lost(op):
            target = column.references
            if target is None:
                continue
            reason = _reason("foreign key", op, column)
            if (target, value) in self._deleted:
                self._add(at, self._deleted[target, value], reason)
            if (target, value) not in self._named:
                self._add_before(at, "owning", target, reason)
        if isinstance(op, DeleteRow):
            self._order_unloaded(at, op)

    def _order_unloaded(self, at: int, op: DeleteRow) -> None:
        """The rows ``op`` deletes without naming them can point to any row another delete
        takes."""
        for table in op.owned:
            for column in table.info.columns:
                if column.references is None or column is table.column:
                    continue
                reason = Reason("foreign key", table.info.cls, column.name)
                self._add_before(at, "naming", column.references, reason)
                self._add_before(at, "owning", column.references, reason)

    def _add(self, before: int, after: int, reason: Reason) -> None:
        if before != after:
            self.edges[before].setdefault(after, reason)

    def _add_before(self, at: int, kind: str, cls: type[object], reason: Reason) -> None:
        """``at`` before every delete that names (or takes unnamed) a row of ``cls``."""
        deletes = (self._naming if kind == "naming" else self._owning)[cls]
        if not deletes:
            return
        junction = self._junctions.get((kind, cls))
        if junction is None:
            junction = self._junction(kind, cls)
            for delete in deletes:
                self._add(junction, delete, reason)
        self._add(at, junction, reason)

    def _after_owning(self, cls: type[object]) -> int:
        """The junction that comes after every delete that takes unnamed rows of ``cls``."""
        junction = self._junctions.get(("after", cls))
        if junction is None:
            junction = self._junction("after", cls)
            for delete in self._owning[cls]:
                self._add(delete, junction, Reason("unique", cls, ""))
        return junction

    def _junction(self, kind: str, cls: type[object]) -> int:
        self._junctions[kind, cls] = len(self._ops) + len(self._junctions)
        return self._junctions[kind, cls]

    @property
    def size(self) -> int:
        return len(self._ops) + len(self._junctions)


def _gained(op: RowOp) -> Iterator[tuple[ColumnInfo, object]]:
    """The values a row has after ``op`` and not before; ``None`` points nowhere and is not
    unique."""
    if isinstance(op, DeleteRow):
        return
    old = op.old if isinstance(op, UpdateRow) else _NOTHING
    yield from _changed(op.info, op.new, old)


def _lost(op: UpdateRow | DeleteRow | InsertRow) -> Iterator[tuple[ColumnInfo, object]]:
    if isinstance(op, InsertRow):
        return
    new = op.new if isinstance(op, UpdateRow) else _NOTHING
    yield from _changed(op.info, op.old, new)


def _changed(
    info: EntityInfo, row: Mapping[str, object], other: Mapping[str, object]
) -> Iterator[tuple[ColumnInfo, object]]:
    for column in info.columns:
        if column.references is None and not column.unique:
            continue
        value = row.get(column.name, UNSET)
        if value is not UNSET and value is not None and other.get(column.name, UNSET) != value:
            yield column, value


def _reason(kind: str, op: RowOp, column: ColumnInfo) -> Reason:
    return Reason(kind, op.info.cls, column.name)
