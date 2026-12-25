"""What a stage of a load plan reads: one statement per parameter and per relation (design 4.7).

A relation's rows are found through the condition on its parent's rows, never through keys
Python has seen, so the statements of a stage go out together, in one round trip. They all see one
snapshot: the transaction is at least REPEATABLE READ.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from platina.core.changes.types import RowSet
from platina.core.expr.nodes import Compare, InValues, Node, Or, Param, conjunction
from platina.core.expr.refs import ColumnRef
from platina.core.expr.selects import (
    CountRows,
    InSelect,
    SelectHaving,
    SelectMatch,
    SelectRows,
    SelectTree,
)
from platina.core.plan.load_plan import (
    AfterLoad,
    ParameterLoad,
    RecursiveLoad,
    RelationLoad,
    RootLoad,
    WhenLoad,
)
from platina.core.schema.entities import EntityMap, RelationInfo
from platina.core.snapshot.storage import RefRow


@dataclass(frozen=True, slots=True)
class LoadSelect:
    """A statement and what it fills: the parameter's own rows, or the relation at ``path`` from
    them."""

    parameter: str
    path: tuple[RelationLoad, ...]
    node: Node


type Named = Mapping[str, Sequence[RefRow] | RowSet[Any]]
"""The rows each parameter names: by refs, or by the condition of a row set."""


def stage_selects(
    stage: Sequence[ParameterLoad], refs: Named, entities: EntityMap, /
) -> tuple[LoadSelect, ...]:
    """The statements of ``stage``. ``refs`` has the refs of each parameter the caller or a
    ``Load.after`` names rows for; a parameter without any reads nothing, nor does what continues
    it."""
    return tuple(_Stage(stage, refs, entities).selects())


class _Stage:
    def __init__(
        self,
        stage: Sequence[ParameterLoad],
        refs: Named,
        entities: EntityMap,
    ) -> None:
        self._stage = {load.parameter: load for load in stage}
        self._refs = refs
        self._entities = entities

    def selects(self) -> Iterator[LoadSelect]:
        for load in self._stage.values():
            match load:
                case RootLoad(name, entity, _, paths) | AfterLoad(name, entity, paths=paths):
                    rows = self._rows(name)
                    if rows is not None:
                        by_key = isinstance(load, AfterLoad) and load.row_set
                        order = ((self._key(entity).name,),) if by_key else ()
                        yield LoadSelect(name, (), SelectRows(entity, rows, order))
                        yield from self._relations(name, (), entity, rows, paths)
                case WhenLoad(name, _, source, condition, column, equals):
                    rows = self._rows(source)
                    if rows is not None:
                        where = conjunction((rows, condition))
                        yield LoadSelect(name, (), SelectMatch(equals, where, column))
                case RecursiveLoad(name, _, source):
                    rows = self._rows(source)
                    if rows is not None:
                        yield LoadSelect(name, (), self._tree(load, rows))

    def _rows(self, parameter: str) -> Node | None:
        """The condition on the rows of ``parameter``; ``None`` when no row is named."""
        load = self._stage[parameter]
        if isinstance(load, WhenLoad):
            source = self._rows(load.source)
            if source is None:
                return None
            return InSelect(load.column, load.equals, conjunction((source, load.condition)))
        refs = self._refs.get(parameter, ())
        if isinstance(refs, RowSet):
            return refs.where
        return _named(refs) if refs else None

    # ------------------------------------------------------------------- relations

    def _relations(
        self,
        parameter: str,
        path: tuple[RelationLoad, ...],
        entity: type[object],
        rows: Node,
        loads: Sequence[RelationLoad],
    ) -> Iterator[LoadSelect]:
        for load in loads:
            here = (*path, load)
            if load.amount == "rows":
                target = load.info.target
                found = self._reached(entity, load, rows)
                yield LoadSelect(
                    parameter, here, SelectRows(target, found, self._order(target, load.info))
                )
                yield from self._relations(parameter, here, target, found, load.children)
            else:
                yield LoadSelect(parameter, here, self._size(entity, load, rows))

    def _size(self, entity: type[object], load: RelationLoad, rows: Node) -> Node:
        """``.count()`` and ``.exists()`` take no condition (#14)."""
        own, theirs = self._link(entity, load.info)
        if load.amount == "count":
            return CountRows(theirs, self._reached(entity, load, rows))
        return SelectHaving(own, rows, theirs)

    def _reached(self, entity: type[object], load: RelationLoad, rows: Node) -> Node:
        """The condition on the rows of a relation, from the one on the rows that have it."""
        own, theirs = self._link(entity, load.info)
        return conjunction((_through(theirs, own, rows), *_given(load.where)))

    def _link(self, entity: type[object], info: RelationInfo) -> tuple[ColumnRef, ColumnRef]:
        """The two columns a relation compares: of ``entity`` and of its target."""
        if info.kind == "many_to_one":
            return ColumnRef(entity, info.key[0]), self._key(info.target)
        return self._key(entity), ColumnRef(info.target, info.key[0])

    def _order(self, entity: type[object], info: RelationInfo) -> tuple[tuple[str, ...], ...]:
        """By ``order_by=``, then by key, so that every attempt reads the same order."""
        if info.kind == "many_to_one":
            return ()
        key = (self._key(entity).name,)
        return (key,) if info.order_by in (None, key) else (info.order_by, key)

    def _key(self, entity: type[object]) -> ColumnRef:
        return ColumnRef(entity, self._entities.entity(entity).key)

    def _tree(self, load: RecursiveLoad, rows: Node) -> Node:
        by, to = self._link(load.entity, load.via.info)
        return SelectTree(
            self._reached(load.start.relation.owner, load.start, rows),
            by,
            to,
            # One step more than allowed: a row found there is reported, not left out.
            load.max_depth + 1,
        )


def _given(where: Node | None) -> tuple[Node, ...]:
    return () if where is None else (where,)


def _through(theirs: ColumnRef, own: ColumnRef, rows: Node) -> Node:
    """``theirs`` among the ``own`` of ``rows``. When the rows are named by ``own`` itself, the
    same values name ``theirs``, and the parent's table is not read again."""
    match rows:
        case Compare("eq", ref, Param() as value) if ref == own:
            return Compare("eq", theirs, value)
        case InValues(ref, values) if ref == own:
            return InValues(theirs, values)
        case _:
            return InSelect(theirs, own, rows)


def _named(refs: Sequence[RefRow]) -> Node:
    """The rows of ``refs``, by the columns they name them with (a key, a Finder's column)."""
    if len(refs) == 1:
        return Compare("eq", refs[0].column, Param(refs[0].value))
    values: dict[ColumnRef, list[Param]] = {}
    for ref in refs:
        values.setdefault(ref.column, []).append(Param(ref.value))
    parts = tuple(InValues(column, tuple(params)) for column, params in values.items())
    return parts[0] if len(parts) == 1 else Or(parts)
