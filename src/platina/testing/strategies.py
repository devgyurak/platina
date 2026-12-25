"""Hypothesis strategies for the rows of an application (design 11.3, 11.11).

``snapshots(Order)`` draws loaded rows with values from the whole range of each column (a ``Decimal``
has at most four places and no ``NaN``), and ``operations(Order)``
writes for ``order.set(*ops)``. What a column's type does not say - a ``Check``, an ``@invariant``,
a rule of the domain - is given as a strategy for that column: ``snapshots(Order,
count=st.integers(1, 9))``.
"""

import enum
import inspect
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from operator import is_
from typing import Any, Final, TypeIs, cast
from uuid import UUID

from hypothesis import strategies as st

from platina.core.changes.types import Op, build_op
from platina.core.errors import UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.checks import column_value_class, declared_type
from platina.core.model.entity import Entity
from platina.core.model.fields import Col, FieldSpec, column_ref, is_column
from platina.core.model.layout import Layout, layout_of
from platina.core.schema.mapping import without_none
from platina.core.schema.types import is_value_class
from platina.core.snapshot.storage import UNSET, LoadedRow, instance_of, state_of

_MOST: Final = 2**63 - 1

_VALUES: Final[dict[type, st.SearchStrategy[Any]]] = {
    int: st.integers(-_MOST - 1, _MOST),
    # NaN is not equal to itself, so a row with it would not be equal to its copy.
    float: st.floats(allow_nan=False),
    Decimal: st.decimals(-(10**12), 10**12, places=4),
    bool: st.booleans(),
    date: st.dates(),
    # A day from both ends, so that every time zone has a date for it.
    datetime: st.datetimes(
        datetime.min + timedelta(days=1), datetime.max - timedelta(days=1), timezones=st.just(UTC)
    ),
    UUID: st.uuids(),
}

_AMOUNTS: Final[dict[type, st.SearchStrategy[Any]]] = {
    int: st.integers(-(10**6), 10**6),
    float: st.floats(-1e6, 1e6),
    Decimal: st.decimals(-(10**6), 10**6, places=4),
}


def snapshots[E: Entity](cls: type[E], /, **fields: st.SearchStrategy[Any]) -> st.SearchStrategy[E]:
    """Loaded rows of ``cls``, as ``cls.stub(...)`` builds them. ``fields`` replaces what is drawn
    for a column; a relation is loaded only when it is given (``items=st.lists(snapshots(Item))``),
    and its rows then get this row's key. All rows of one draw have keys that differ, but for a key
    that a strategy was given. A foreign key that is never NULL is drawn by ``stub``."""
    layout = layout_of(cls)
    unknown = [name for name in fields if name not in (*layout.names, *layout.relations)]
    if unknown:
        raise UsageError(
            f"snapshots({cls.__qualname__}) got {unknown[0]!r}, which is not a field or relation",
            entity=cls,
            hint=f"{cls.__qualname__} has {', '.join((*layout.names, *layout.relations))}",
        )
    # Annotations are read when a row is drawn: a class may refer to one that comes later.
    return st.deferred(lambda: _rows(cls, layout, fields))


def operations[E: Entity](cls: type[E], /) -> st.SearchStrategy[list[Op[E]]]:
    """Writes to some of the columns of ``cls``, for ``row.set(*operations)``, or for
    ``Order.items.update(item, *operations)`` when a root owns the rows: a plain column or a
    whole embedded value gets any value its type allows, and a number may be added to, by a million
    at most. Foreign keys and relations are left to the test."""
    layout = layout_of(cls)

    def assignments() -> st.SearchStrategy[list[Op[E]]]:
        plain = [
            (name, spec)
            for name, spec in zip(layout.names, layout.specs, strict=True)
            if spec.kind in ("column", "embedded")
        ]
        written = st.lists(st.sampled_from(plain), unique_by=lambda one: one[0]) if plain else None
        if written is None:
            return st.just([])
        return written.flatmap(
            lambda some: st.tuples(*(_assignment(cls, name, spec) for name, spec in some)).map(list)
        )

    return st.deferred(assignments)


def _assignment[E: Entity](cls: type[E], name: str, spec: FieldSpec) -> st.SearchStrategy[Op[E]]:
    ref = ColumnRef(cls, name)

    def assigned(value: object) -> Op[E]:
        return build_op(ref, "to", value)

    def added(value: object) -> Op[E]:
        return build_op(ref, "add", value)

    declared, nullable = without_none(declared_type(ref, operation="operations(...)"))
    amounts = None if nullable else _AMOUNTS.get(cast("type", declared))
    assignments = _column(ref, spec).map(assigned)
    return assignments if amounts is None else assignments | amounts.map(added)


def _rows[E: Entity](
    cls: type[E], layout: Layout, fields: dict[str, st.SearchStrategy[Any]]
) -> st.SearchStrategy[E]:
    related = {
        column_ref(column).name
        for name, spec in layout.relations.items()
        if name in fields and spec.kind == "many_to_one" and is_column(column := spec.target())
    }
    drawn = {
        name: found
        for name, spec in zip(layout.names, layout.specs, strict=True)
        if name not in fields
        and name not in related
        and (found := _stored(ColumnRef(cls, name), spec)) is not None
    }
    # What `stub` may replace: the row gets another key when it is drawn for a relation.
    loose = frozenset(
        name
        for name, spec in zip(layout.names, layout.specs, strict=True)
        if name in drawn and spec.kind in ("pk", "fk")
    )

    key_name = layout.names[layout.key]

    def built(given: dict[str, Any]) -> E:
        keys = _Keys()
        related = {name: given[name] for name in layout.relations if name in given}
        for rows in related.values():
            keys.keep(rows)
        given = given | {key_name: keys.take(cls, given[key_name], drawn=key_name in drawn)}
        row = cls.stub(**(given | {name: keys.apart(rows) for name, rows in related.items()}))
        return instance_of(cls, _loosened(_loaded(row), loose))

    return st.fixed_dictionaries(drawn | fields).map(built)


def _loaded(row: Entity) -> LoadedRow:
    state = state_of(row)
    assert isinstance(state, LoadedRow)
    return state


def _loosened(state: LoadedRow, loose: frozenset[str]) -> LoadedRow:
    return replace(state, stub=(state.stub or frozenset()) | loose)


def _changed(row: Entity, values: Mapping[int, object], relations: Mapping[str, object]) -> Entity:
    """``row`` with other values and relations; the same object when they are not other ones."""
    state = _loaded(row)
    found = tuple(values.get(index, value) for index, value in enumerate(state.values))
    same = all(map(is_, found, state.values, strict=True)) and all(
        _same(one, state.relations[name]) for name, one in relations.items()
    )
    return (
        row if same else instance_of(type(row), replace(state, values=found, relations=relations))
    )


def _same(one: object, other: object) -> bool:
    if not isinstance(one, tuple) or not isinstance(other, tuple):
        return one is other
    ones, others = cast("tuple[object, ...]", one), cast("tuple[object, ...]", other)
    return all(map(is_, ones, others, strict=True))


class _Keys:
    """Gives the rows that are drawn for one row keys that differ, in each class and at any depth.
    Keys that the test gave stay."""

    def __init__(self) -> None:
        self._taken: Final[set[tuple[type[object], object]]] = set()
        self._made: Final[dict[int, Entity]] = {}

    def keep(self, rows: object) -> None:
        """Note the keys that the test gave to ``rows`` and to those of their relations."""
        for row in _each(rows):
            state = _loaded(row)
            if not _is_drawn(row, state):
                self._taken.add((type(row), _key(row, state)))
            for related in state.relations.values():
                self.keep(related)

    def take(self, cls: type[Entity], key: object, *, drawn: bool) -> object:
        """``key``, or the next free one when it was drawn and another row has it."""
        while drawn and (cls, key) in self._taken:
            key = _next(key)
        self._taken.add((cls, key))
        return key

    def apart(self, rows: object) -> object:
        """``rows``, one or the list of a relation, with a free key for one that is taken."""
        if _is_several(rows):
            return [self.apart(one) for one in rows]
        return self._apart(rows) if _is_loaded(rows) else rows  # `stub` says what is wrong with it

    def _apart(self, row: Entity) -> Entity:
        """The row, which takes the rows of its relations along. One that several rows point at is
        the same row for each."""
        if id(row) in self._made:
            return self._made[id(row)]
        cls, state = type(row), _loaded(row)
        key = self.take(cls, _key(row, state), drawn=_is_drawn(row, state))
        values = list(state.values)
        values[layout_of(cls).key] = key
        relations = dict(state.relations)
        for name, related in state.relations.items():
            spec = layout_of(cls).relations[name]
            target = spec.target()
            assert is_column(target)  # `stub` read it
            column = column_ref(target)
            index = layout_of(column.owner).names.index(column.name)
            if spec.kind == "many_to_one":
                if related is not None:
                    one = self._apart(cast("Entity", related))
                    relations[name] = one
                    values[index] = _key(one, _loaded(one))
                continue
            relations[name] = tuple(
                _changed(one, {index: key}, _loaded(one).relations)
                for one in map(self._apart, _each(related))
            )
        made = self._made[id(row)] = _changed(row, dict(enumerate(values)), relations)
        return made


def _each(rows: object) -> list[Entity]:
    return [one for one in (rows if _is_several(rows) else (rows,)) if _is_loaded(one)]


def _is_several(rows: object) -> TypeIs[Sequence[object]]:
    return isinstance(rows, Sequence) and not isinstance(rows, (str, bytes))


def _is_loaded(row: object) -> TypeIs[Entity]:
    return isinstance(row, Entity) and isinstance(state_of(row), LoadedRow)


def _key(row: Entity, state: LoadedRow) -> object:
    return state.values[layout_of(type(row)).key]


def _is_drawn(row: Entity, state: LoadedRow) -> bool:
    """Whether the test did not give the key. A stub may have none."""
    layout = layout_of(type(row))
    return layout.names[layout.key] in (state.stub or ()) and _key(row, state) is not UNSET


def _next(key: object) -> object:
    """A row in a relation has an ``identity`` or UUID key."""
    if isinstance(key, UUID):
        return UUID(int=(key.int + 1) % 2**128)
    return cast("int", key) % _MOST + 1


def _stored(ref: ColumnRef, spec: FieldSpec) -> st.SearchStrategy[Any] | None:
    """What a stored row can hold in the column; ``None`` when ``stub`` finds a value."""
    nullable = without_none(declared_type(ref, operation="snapshots(...)"))[1]
    match spec.kind:
        case "parent_fk":
            return None
        case "fk":
            return _column(ref, spec) if nullable else None
        case "version":
            return st.integers(1, _MOST)
        case "pk" if spec.generated == "identity":
            return st.integers(1, _MOST)
        case _:
            return _column(ref, spec)


def _column(ref: ColumnRef, spec: FieldSpec) -> st.SearchStrategy[Any]:
    nullable = without_none(declared_type(ref, operation="snapshots(...)"))[1]
    values = _of(column_value_class(ref, "snapshots(...)"), spec.length)
    return st.none() | values if nullable else values


def _of(cls: type[Any], length: int | None) -> st.SearchStrategy[Any]:
    if cls is str:  # PostgreSQL stores no NUL, and UTF-8 has no surrogates
        return st.text(st.characters(codec="utf-8", exclude_characters="\0"), max_size=length)
    if issubclass(cls, enum.Enum):
        members: type[enum.Enum] = cls
        return st.sampled_from(list(members))
    return _embedded(cls) if is_value_class(cls) else _VALUES[cls]


def _embedded(cls: type[Any]) -> st.SearchStrategy[Any]:
    parts = {
        name: _column(ColumnRef(cls, name), cast("Col[Any]", vars(cls)[name]).spec())
        for name in inspect.signature(cls).parameters
    }
    return st.builds(cls, **parts)
