"""The statements that read rows, as nodes: what the sealed load plan asks for, and the queries of
the query path (design 4.3, 4.7, 10.6).

They follow the node rules, so a statement without its values is its own compile-cache key. A
condition reads the columns of one entity, the rows of the ``SELECT`` it stands in; another
entity's rows are reached through :class:`InSelect` only. :class:`SelectColumns` is the one that
reads several entities, each at most once.
"""

from dataclasses import dataclass

from platina.core.expr.nodes import Node, Param
from platina.core.expr.refs import ColumnRef, RelationRef


@dataclass(frozen=True, slots=True)
class InSelect(Node):
    """``ref IN (SELECT column FROM ... WHERE where)``, over the rows of ``column``'s entity."""

    ref: ColumnRef
    column: ColumnRef
    where: Node


@dataclass(frozen=True, slots=True)
class SelectRows(Node):
    """Every column of the rows of ``entity`` that match, ordered by the field paths."""

    entity: type[object]
    where: Node
    order_by: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class CountRows(Node):
    """``key`` and the number of rows for each value of ``key``; a value without rows is left
    out."""

    key: ColumnRef
    where: Node


@dataclass(frozen=True, slots=True)
class SelectHaving(Node):
    """``key`` of the rows that match ``where`` and that some row points to with ``child``."""

    key: ColumnRef
    where: Node
    child: ColumnRef


@dataclass(frozen=True, slots=True)
class SelectMatch(Node):
    """For each row that matches ``where``, every column of the row whose ``column`` equals its
    ``equals``: ``NULL``s when there is none. So a condition that is false (no row) differs from a
    row that is missing."""

    equals: ColumnRef
    where: Node
    column: ColumnRef


@dataclass(frozen=True, slots=True)
class SelectTree(Node):
    """The rows of one entity that match ``where`` and those reached from them in at most
    ``steps`` steps, each once: its smallest number of steps, then every column. A step goes from
    a row to the rows whose ``to`` equals its ``by``."""

    where: Node
    by: ColumnRef
    to: ColumnRef
    steps: int


@dataclass(frozen=True, slots=True)
class Join(Node):
    """The rows of ``target`` that ``relation`` gives; ``outer`` keeps a row that has none."""

    relation: RelationRef
    target: type[object]
    outer: bool


@dataclass(frozen=True, slots=True)
class SelectColumns(Node):
    """``select(...)``: named columns and aggregates over the rows of ``root`` and its joins."""

    columns: tuple[tuple[str, Node | ColumnRef], ...]
    root: type[object]
    joins: tuple[Join, ...]
    where: Node
    group_by: tuple[ColumnRef, ...]
    order_by: tuple[tuple[ColumnRef, bool], ...]
    """Each column and whether it is in descending order."""
    limit: Param | None
