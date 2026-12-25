"""AST and commit statements to SQL: what the dialects share (design 10.6).

A dialect inherits :class:`Compiler` and gives the parts that differ. The text of a statement
depends on its structure only, never on a value, so it is compiled once and kept: under the node
without its values (``cache_key.split``), or under the table and columns a commit statement
writes. The cache belongs to the compiler of one app. Two threads that miss at once both compile,
and get the same text.
"""

from abc import ABC, abstractmethod
from collections.abc import Hashable, Iterator, Mapping, Sequence
from functools import partial
from types import MappingProxyType
from typing import Final

from platina.core.engine.dialect import CompiledSQL, DialectCapabilities
from platina.core.expr.cache_key import split
from platina.core.expr.nodes import (
    And,
    Compare,
    CompareOp,
    InValues,
    IsNull,
    Node,
    Not,
    Or,
    Param,
)
from platina.core.expr.refs import ColumnRef
from platina.core.expr.selects import (
    CountRows,
    InSelect,
    SelectHaving,
    SelectMatch,
    SelectRows,
    SelectTree,
)
from platina.core.plan.options import Isolation
from platina.core.planner.commit import DeleteRows, InsertRows, Statement, UpdateRows
from platina.core.planner.upserts import UpsertRows
from platina.core.schema.entities import ColumnInfo, EntityInfo, EntityMap
from platina.core.schema.mapping import ColumnType
from platina.sql.compiler.text import Slots, Template, quoted
from platina.sql.compiler.values import bound, bound_all

_COMPARE: Final[Mapping[CompareOp, str]] = MappingProxyType(
    {"eq": "=", "ne": "<>", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
)


class Compiler(ABC):
    """Compiles for the entities of one app."""

    def __init__(self, entities: EntityMap, /) -> None:
        self._entities = entities
        self._cache: dict[Hashable, Template] = {}
        self._walk = self._free_name("walk")
        self._found = self._free_name("found")

    @property
    @abstractmethod
    def capabilities(self) -> DialectCapabilities: ...

    # ------------------------------------------------------------------- statements

    def read(self, node: Node, /) -> CompiledSQL:
        key, values = _split(node)
        template = self._cache.get(key)
        if template is None:
            slots = Slots()
            template = slots.template(self.select(node, slots))
            if len(slots) != len(values):
                raise TypeError(
                    f"{type(node).__qualname__} was compiled with {len(slots)} values and has "
                    f"{len(values)}: a node's fields are compiled once each, in their order"
                )
            self._cache[key] = template
        return CompiledSQL(template.sql, template.params(values))

    def write(
        self, statement: Statement | UpsertRows, /, *, keep_keys: int | None = None
    ) -> CompiledSQL:
        """Values are bound as one array per column, so the text does not depend on the number of
        rows."""
        key: Hashable
        values: Sequence[object]
        match statement:
            case InsertRows(entity, columns, rows):
                key = ("insert", entity.cls, tuple(column.name for column in columns))
                values = _by_column(rows, len(columns)) if columns else [len(rows)]
            case UpdateRows(entity, columns, version, rows):
                names = tuple((column.name, kind) for column, kind in columns)
                key = ("update", entity.cls, (*names, version))
                values = _by_column(rows, 1 + len(columns))
            case UpsertRows(entity, columns, starts, version, rows):
                names = tuple((column.name, kind) for column, kind in columns)
                started = tuple(column.name for column in starts)
                key = ("upsert", entity.cls, (*names, version), started)
                values = _by_column(rows, 1 + len(columns) + len(starts))
            case DeleteRows(targets):
                key = ("delete", tuple((one.entity.cls, one.column.name) for one in targets))
                values = [one.keys for one in targets]
        template = self._cache.get(key)
        if template is None:
            slots = Slots()
            template = slots.template(self._write(statement, slots))
            self._cache[key] = template
        compiled = CompiledSQL(template.sql, template.params(values))
        return compiled if keep_keys is None else self.keeping_keys(compiled, keep_keys)

    def _write(self, statement: Statement | UpsertRows, slots: Slots) -> str:
        match statement:
            case InsertRows():
                return self.insert(statement, slots)
            case UpdateRows():
                return self.update(statement, slots)
            case UpsertRows():
                return self.upsert(statement, slots)
            case DeleteRows():
                return self.delete(statement, slots)

    @abstractmethod
    def insert(self, statement: InsertRows, slots: Slots, /) -> str: ...

    @abstractmethod
    def keeping_keys(self, insert: CompiledSQL, number: int, /) -> CompiledSQL:
        """``insert``, which also keeps the keys it returns under ``number`` for ``store_result``."""

    @abstractmethod
    def update(self, statement: UpdateRows, slots: Slots, /) -> str: ...

    @abstractmethod
    def upsert(self, statement: UpsertRows, slots: Slots, /) -> str: ...

    @abstractmethod
    def delete(self, statement: DeleteRows, slots: Slots, /) -> str: ...

    # ------------------------------------------------------------------- what differs

    @abstractmethod
    def type_name(self, column: ColumnType, /) -> str:
        """The type a parameter for ``column`` is cast to."""

    @abstractmethod
    def is_one_of(self, column: str, slot: str, of: ColumnType, /) -> str:
        """``column`` is one of the values of the array ``slot``; false for an empty one."""

    # ------------------------------------------------------------------- the transaction

    @abstractmethod
    def begin(self, isolation: Isolation, /) -> CompiledSQL: ...

    @abstractmethod
    def budget(self) -> CompiledSQL: ...

    @abstractmethod
    def claim(self, run_id: str, /) -> CompiledSQL: ...

    @abstractmethod
    def transaction_id(self) -> CompiledSQL: ...

    @abstractmethod
    def position(self) -> CompiledSQL: ...

    def commit(self) -> CompiledSQL:
        return CompiledSQL("COMMIT")

    def rollback(self) -> CompiledSQL:
        return CompiledSQL("ROLLBACK")

    # ------------------------------------------------------------------- reading rows

    def select(self, node: Node, slots: Slots, /) -> str:
        """A statement that reads rows. Fields are compiled in their order, the order of the
        values."""
        match node:
            case SelectRows(entity, where, order_by):
                info = self._entities.entity(entity)
                sql = (
                    f"SELECT {self.columns(info, 't')} FROM {quoted(info.table)} AS t "
                    f"WHERE {self.condition(where, 't', slots)}"
                )
                order = ", ".join(f"t.{quoted(info.column(*path).name)}" for path in order_by)
                return f"{sql} ORDER BY {order}" if order else sql
            case CountRows(key, where):
                column = self.column(key, "t")
                return (
                    f"SELECT {column}, count(*) FROM {self.table(key)} AS t "
                    f"WHERE {self.condition(where, 't', slots)} GROUP BY {column}"
                )
            case SelectHaving(key, where, child):
                return (
                    f"SELECT {self.column(key, 't')} FROM {self.table(key)} AS t "
                    f"WHERE {self.condition(where, 't', slots)} AND EXISTS "
                    f"(SELECT 1 FROM {self.table(child)} AS c "
                    f"WHERE {self.column(child, 'c')} = {self.column(key, 't')})"
                )
            case SelectMatch(equals, where, column):
                info = self._entities.entity(column.owner)
                return (
                    f"SELECT {self.columns(info, 'm')} FROM {self.table(equals)} AS t "
                    f"LEFT JOIN {quoted(info.table)} AS m "
                    f"ON {self.column(column, 'm')} = {self.column(equals, 't')} "
                    f"WHERE {self.condition(where, 't', slots)}"
                )
            case SelectTree():
                return self.tree(node, slots)
            case _:
                raise TypeError(f"{type(node).__qualname__} is not a statement")

    def tree(self, node: SelectTree, slots: Slots, /) -> str:
        """``UNION`` keeps a row once per number of steps, so data with a cycle ends at
        ``steps``."""
        info = self._entities.entity(node.by.owner)
        table, key = quoted(info.table), quoted(info.key)
        walk, found = self._walk, self._found
        start = self.condition(node.where, "t", slots)
        return (
            f"WITH RECURSIVE {walk} (id, steps) AS ("
            f"SELECT t.{key}, 0 FROM {table} AS t WHERE {start} "
            f"UNION "
            f"SELECT n.{key}, {walk}.steps + 1 FROM {walk} "
            f"JOIN {table} AS p ON p.{key} = {walk}.id "
            f"JOIN {table} AS n ON {self.column(node.to, 'n')} = {self.column(node.by, 'p')} "
            f"WHERE {walk}.steps < {node.steps}), "
            f"{found} (id, steps) AS (SELECT id, min(steps) FROM {walk} GROUP BY id) "
            f"SELECT {found}.steps, {self.columns(info, 't')} FROM {found} "
            f"JOIN {table} AS t ON t.{key} = {found}.id ORDER BY {found}.steps, t.{key}"
        )

    # ------------------------------------------------------------------- conditions

    def condition(self, node: Node, alias: str, slots: Slots, /) -> str:
        """A condition over the row ``alias``, or over the one row of a ``CHECK`` when it is
        empty. What it returns can stand beside ``AND``."""
        match node:
            case Compare(op, left, Param()):
                of = self._info(left).type
                slot = slots.take(partial(bound, of.kind))
                return f"{self.column(left, alias)} {_COMPARE[op]} {slot}::{self.type_name(of)}"
            case Compare(op, left, ColumnRef() as right):
                return f"{self.column(left, alias)} {_COMPARE[op]} {self.column(right, alias)}"
            case IsNull(ref, negated):
                return f"{self.column(ref, alias)} IS {'NOT ' if negated else ''}NULL"
            case InValues(ref):
                of = self._info(ref).type
                slot = slots.take(partial(bound_all, of.kind))
                return self.is_one_of(self.column(ref, alias), slot, of)
            case InSelect(ref, column, where):
                inner = f"{alias}i"
                return (
                    f"{self.column(ref, alias)} IN (SELECT {self.column(column, inner)} "
                    f"FROM {self.table(column)} AS {inner} "
                    f"WHERE {self.condition(where, inner, slots)})"
                )
            case And(parts):
                return " AND ".join(self._parts(parts, alias, slots)) or "TRUE"
            case Or(parts):
                joined = " OR ".join(self._parts(parts, alias, slots))
                return f"({joined})" if joined else "FALSE"
            case Not(part):
                return f"NOT ({self.condition(part, alias, slots)})"
            case _:
                raise TypeError(f"{type(node).__qualname__} is not a condition")

    def _parts(self, parts: Sequence[Node], alias: str, slots: Slots) -> Iterator[str]:
        return (self.condition(part, alias, slots) for part in parts)

    # ------------------------------------------------------------------- names

    def _free_name(self, name: str) -> str:
        """``name``, or a longer one when the app has a table of that name: in a statement with a
        ``WITH`` query, its name hides the table."""
        tables = {info.table for info in self._entities.entities}
        while name in tables:
            name += "_"
        return name

    def columns(self, info: EntityInfo, alias: str, /) -> str:
        return ", ".join(f"{alias}.{quoted(column.name)}" for column in info.columns)

    def column(self, ref: ColumnRef, alias: str, /) -> str:
        name = quoted(self._info(ref).name)
        return f"{alias}.{name}" if alias else name

    def table(self, ref: ColumnRef, /) -> str:
        return quoted(self._entities.entity(ref.owner).table)

    def _info(self, ref: ColumnRef) -> ColumnInfo:
        return self._entities.entity(ref.owner).column(*_path(ref))


def _split(node: Node) -> tuple[Hashable, tuple[object, ...]]:
    found = split(node)
    key: object = found.key
    if not isinstance(key, Hashable):
        raise TypeError("a cache key is hashable")
    return key, found.values


def _path(ref: ColumnRef) -> tuple[str, ...]:
    return (ref.name,) if ref.part is None else (ref.name, *_path(ref.part))


def _by_column(rows: Sequence[tuple[object, ...]], count: int) -> list[object]:
    return [[row[at] for row in rows] for at in range(count)]
