"""The rows of a load stage as the snapshots a use case gets (design 4.7, 10.5).

:func:`named_rows` gives the refs that name a stage's rows, and :func:`stage_values` turns what
the database answered into a value per parameter. A row that has to exist and does not is
``NotFound``; ``None`` is a row nobody asked for.
"""

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeIs, cast

from platina.core.changes.types import RowSet
from platina.core.errors import DatabaseError, NotFound, UsageError, VersionMismatch
from platina.core.plan.load_plan import (
    AfterLoad,
    ParameterLoad,
    RecursiveLoad,
    RelationLoad,
    RootLoad,
    WhenLoad,
)
from platina.core.plan.selects import LoadSelect
from platina.core.plan.usecases import UsecaseRecord
from platina.core.schema.entities import ColumnInfo, EntityInfo, EntityMap, RelationInfo
from platina.core.schema.types import is_entity_class
from platina.core.snapshot.partial import CountedRows, ExistingRows, FilteredRows
from platina.core.snapshot.shape import shape_of
from platina.core.snapshot.storage import LoadedRow, RefRow, instance_of, state_of

type Refs = Mapping[str, tuple[RefRow, ...] | RowSet[Any]]
type Table = Sequence[tuple[object, ...]]


# --------------------------------------------------------------------------- what to load


def named_rows(
    record: UsecaseRecord, stage: Sequence[ParameterLoad], values: Mapping[str, object], /
) -> Refs:
    """What names the rows of each parameter of ``stage``: the ref the caller bound, or the refs or
    the row set its ``Load.after`` function returns for the values loaded so far."""
    found: dict[str, tuple[RefRow, ...] | RowSet[Any]] = {}
    for load in stage:
        match load:
            case RootLoad(name):
                found[name] = _bound(record, load, values[name])
            case AfterLoad(name, function=function, arguments=arguments):
                try:
                    returned = function(**{one: values[one] for one in arguments})
                except UsageError as error:
                    called = getattr(function, "__qualname__", "the function")
                    raise type(error)(
                        *error.args,
                        usecase=error.usecase or record.name,
                        entity=error.entity,
                        field=error.field,
                        location=error.location or record.location,
                        hint=error.hint,
                        details=(*error.details, ("In", f"{called}(...), which loads {name}")),
                    ).with_traceback(error.__traceback__) from error.__cause__
                found[name] = checked_return(record, load, returned)
            case WhenLoad() | RecursiveLoad():
                pass
    return found


def _bound(record: UsecaseRecord, load: RootLoad, value: object) -> tuple[RefRow, ...]:
    if value is None and load.optional:
        return ()
    ref = _ref(load.entity, value)
    if ref is None:
        raise _usage(
            record,
            load,
            f"{load.parameter} was bound to {_described(value)}, not a ref of "
            f"{load.entity.__qualname__}",
            f"bind `{load.entity.__qualname__}.ref(id)` or a Finder's ref",
        )
    return (ref,)


def checked_return(
    record: UsecaseRecord, load: AfterLoad, value: object
) -> tuple[RefRow, ...] | RowSet[Any]:
    """What the function of a ``Load.after`` returned."""
    if load.row_set:
        return _row_set(record, load, value)
    if not load.many:
        if value is None and load.optional:
            return ()
        return (_returned_ref(record, load, value),)
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise _no_ref(record, load, _described(value))
    return tuple(_returned_ref(record, load, one) for one in cast("Sequence[object]", value))


def _row_set(record: UsecaseRecord, load: AfterLoad, value: object) -> RowSet[Any]:
    if _is_row_set(value):
        if value.entity is load.entity:
            return value
        got = f"rows of {value.entity.__qualname__}"
    else:
        got = _described(value)
    name = getattr(load.function, "__qualname__", "the function")
    entity = load.entity.__qualname__
    raise _usage(
        record,
        load,
        f"{name}(...), which loads {load.parameter}, returned {got}, not a row set of {entity}",
        f"return `{entity}.where(...)`; for no row, a condition that none matches",
    )


# Takes ``object`` on purpose: a function may return anything.
def _is_row_set(value: object) -> TypeIs[RowSet[Any]]:
    return isinstance(value, RowSet)


def _returned_ref(record: UsecaseRecord, load: AfterLoad, value: object) -> RefRow:
    ref = _ref(load.entity, value)
    if ref is None:
        found = _described(value)
        raise _no_ref(record, load, f"a list with {found}" if load.many else found)
    return ref


def _no_ref(record: UsecaseRecord, load: AfterLoad, returned: str) -> UsageError:
    name = getattr(load.function, "__qualname__", "the function")
    entity = load.entity.__qualname__
    return _usage(
        record,
        load,
        f"{name}(...), which loads {load.parameter}, returned {returned}, not "
        f"{'a list of refs' if load.many else 'a ref'} of {entity}",
        f"return `{'[' if load.many else ''}{entity}.ref(id){']' if load.many else ''}`: the run "
        "loads the row",
    )


def _ref(entity: type[object], value: object) -> RefRow | None:
    if type(value) is not entity:
        return None
    state = state_of(value)
    return state if isinstance(state, RefRow) else None


def _described(value: object) -> str:
    cls = type(value)
    if value is None or not is_entity_class(cls):
        return "None" if value is None else cls.__qualname__
    if isinstance(state_of(value), RefRow):
        return f"a ref of {cls.__qualname__}"
    return f"a row of {cls.__qualname__}"


# --------------------------------------------------------------------------- what was loaded


@dataclass(frozen=True, slots=True)
class LoadedRows:
    """The rows of each statement of a stage, by parameter and the relations' names."""

    tables: Mapping[tuple[str, ...], Table]

    @staticmethod
    def of(selects: Sequence[LoadSelect], tables: Sequence[Table]) -> LoadedRows:
        return LoadedRows(
            {
                (one.parameter, *(load.relation.name for load in one.path)): table
                for one, table in zip(selects, tables, strict=True)
            }
        )


def stage_values(
    record: UsecaseRecord,
    stage: Sequence[ParameterLoad],
    refs: Refs,
    rows: LoadedRows,
    entities: EntityMap,
    /,
) -> dict[str, object]:
    """The value of every parameter ``stage`` loads."""
    builder = _Builder(record, refs, rows, entities)
    return {load.parameter: builder.value(load) for load in stage}


class _Builder:
    def __init__(
        self, record: UsecaseRecord, refs: Refs, rows: LoadedRows, entities: EntityMap
    ) -> None:
        self._record = record
        self._refs = refs
        self._rows = rows
        self._entities = entities

    def value(self, load: ParameterLoad) -> object:
        match load:
            case RootLoad(name):
                return self._one(load, self._named(name), missing_ok=False)
            case AfterLoad(name, many=False, missing_ok=missing_ok):
                return self._one(load, self._named(name), missing_ok=missing_ok)
            case AfterLoad(name, row_set=True):
                return tuple(self._entities_at(load.entity, (name,), load.paths))
            case AfterLoad(name):
                return self._several(load, self._named(name))
            case WhenLoad():
                return self._conditional(load)
            case RecursiveLoad():
                return self._tree(load)

    def _named(self, parameter: str) -> tuple[RefRow, ...]:
        refs = self._refs[parameter]
        assert isinstance(refs, tuple)
        return refs

    def _one(
        self, load: RootLoad | AfterLoad, refs: Sequence[RefRow], *, missing_ok: bool
    ) -> object:
        if not refs:
            return None
        (ref,) = refs
        found = self._entities_at(load.entity, (load.parameter,), load.paths)
        if not found:
            if missing_ok:
                return None
            raise self._not_found(load)
        self._check_version(load, ref, found[0])
        return found[0]

    def _several(self, load: AfterLoad, refs: Sequence[RefRow]) -> tuple[object, ...]:
        """One row per ref, in the order of the refs, also for a ref that occurs twice."""
        if not refs:
            return ()
        names = shape_of(load.entity).names
        by_ref: dict[tuple[str, object], object] = {}
        columns = {ref.column.name for ref in refs}
        for entity in self._entities_at(load.entity, (load.parameter,), load.paths):
            values = _loaded(entity).values
            for column in columns:
                by_ref[column, values[names.index(column)]] = entity
        found: list[object] = []
        for ref in refs:
            entity = by_ref.get((ref.column.name, ref.value))
            if entity is None:
                raise self._not_found(load)
            self._check_version(load, ref, entity)
            found.append(entity)
        return tuple(found)

    def _conditional(self, load: WhenLoad) -> object:
        table = self._rows.tables.get((load.parameter,), ())
        if not table:
            return None  # the condition is false, or there is no row to read it from
        info = self._entities.entity(load.entity)
        key = [column.name for column in info.columns].index(info.key)
        if table[0][key] is None:
            if load.missing_ok:
                return None
            raise self._not_found(load)
        return _entity(info, self._fields_of(info, table[0]), {})

    def _tree(self, load: RecursiveLoad) -> tuple[object, ...]:
        info = self._entities.entity(load.entity)
        found: list[object] = []
        for steps, *row in self._rows.tables.get((load.parameter,), ()):
            if isinstance(steps, int) and steps > load.max_depth:
                raise _usage(
                    self._record,
                    load,
                    f"{load.parameter} has rows more than max_depth={load.max_depth} steps away",
                    "raise max_depth: rows are never left out silently",
                )
            found.append(_entity(info, self._fields_of(info, row), {}))
        return tuple(found)

    # ------------------------------------------------------------------- relations

    def _entities_at(
        self, cls: type[object], path: tuple[str, ...], loads: Sequence[RelationLoad]
    ) -> list[object]:
        """The rows at ``path`` with their relations."""
        info = self._entities.entity(cls)
        relations = [
            (load.relation.name, self._relation(info, load, (*path, load.relation.name)))
            for load in loads
        ]
        found: list[object] = []
        for row in self._rows.tables[path]:
            values = self._fields_of(info, row)
            found.append(_entity(info, values, {name: of(values) for name, of in relations}))
        return found

    def _relation(
        self, info: EntityInfo, load: RelationLoad, path: tuple[str, ...]
    ) -> Callable[[tuple[object, ...]], object]:
        """What the relation of a row holds, from the row's values."""
        key = shape_of(info.cls).key
        if load.amount == "count":
            counts = {row[0]: row[1] for row in self._rows.tables[path]}

            def counted(values: tuple[object, ...]) -> object:
                number = counts.get(values[key], 0)
                return CountedRows(load.relation, number if isinstance(number, int) else 0)

            return counted
        if load.amount == "exists":
            having = {row[0] for row in self._rows.tables[path]}
            return lambda values: ExistingRows(load.relation, values[key] in having)
        found = self._entities_at(load.info.target, path, load.children)
        if load.info.kind == "many_to_one":
            return _single(info, load.info, found)
        return _collection(load, found, key)

    def _fields_of(self, info: EntityInfo, row: Sequence[object]) -> tuple[object, ...]:
        """The fields of a row, in the order of its shape, from the columns of its table."""
        fields = dict(_fields(self._record.name, info, row))
        return tuple(fields[name] for name in shape_of(info.cls).names)

    # ------------------------------------------------------------------- errors

    def _check_version(self, load: RootLoad | AfterLoad, ref: RefRow, entity: object) -> None:
        if ref.expected_version is None:
            return
        info = self._entities.entity(load.entity)
        name = next(column.name for column in info.columns if column.role == "version")
        version = _loaded(entity).values[shape_of(load.entity).names.index(name)]
        if version != ref.expected_version:
            raise VersionMismatch(
                f"{load.parameter} has {name} {version}, not the expected {ref.expected_version}",
                usecase=self._record.name,
                entity=load.entity,
                field=name,
                hint="someone changed the row since it was read: show the new state and ask again",
            )

    def _not_found(self, load: RootLoad | AfterLoad | WhenLoad) -> NotFound:
        name = load.entity.__qualname__
        if isinstance(load, RootLoad):
            message, hint = f"{load.parameter}: the bound ref names no {name}", None
        else:
            message = f"{load.parameter}: a row that its load names does not exist"
            hint = 'write `missing="none"` if the row may be absent'
            if isinstance(load, AfterLoad) and load.many:
                hint = "return refs only of rows that exist"
        return NotFound(
            message,
            usecase=self._record.name,
            entity=load.entity,
            location=self._record.location,
            hint=hint,
        )


def _single(
    info: EntityInfo, relation: RelationInfo, found: Sequence[object]
) -> Callable[[tuple[object, ...]], object]:
    own = shape_of(info.cls).names.index(relation.key[0])
    by_key = {_key(entity): entity for entity in found}
    return lambda values: by_key.get(values[own])


def _collection(
    load: RelationLoad, found: Sequence[object], key: int
) -> Callable[[tuple[object, ...]], object]:
    theirs = shape_of(load.info.target).names.index(load.info.key[0])
    groups: dict[object, list[object]] = {}
    for entity in found:
        groups.setdefault(_loaded(entity).values[theirs], []).append(entity)
    whole = load.where is None

    def rows_of(values: tuple[object, ...]) -> object:
        rows = groups.get(values[key], ())
        return tuple(rows) if whole else FilteredRows(rows)

    return rows_of


# --------------------------------------------------------------------------- one row


def _entity(
    info: EntityInfo, values: tuple[object, ...], relations: Mapping[str, object]
) -> object:
    return instance_of(info.cls, LoadedRow(values, relations) if relations else LoadedRow(values))


def _loaded(entity: object) -> LoadedRow:
    state = state_of(entity)
    if not isinstance(state, LoadedRow):
        raise TypeError("a loaded entity holds its row")
    return state


def _key(entity: object) -> object:
    return _loaded(entity).values[shape_of(type(entity)).key]


def _fields(usecase: str, info: EntityInfo, row: Sequence[object]) -> Iterator[tuple[str, object]]:
    embedded: dict[str, tuple[type[object], dict[str, object]]] = {}
    for column, stored in zip(info.columns, row, strict=True):
        value = _value(usecase, info, column, stored)
        if column.embedded is None:
            yield column.path[0], value
        else:
            embedded.setdefault(column.path[0], (column.embedded, {}))[1][column.path[1]] = value
    for name, (cls, parts) in embedded.items():
        yield name, cls(**parts)


def _value(usecase: str, info: EntityInfo, column: ColumnInfo, stored: object) -> object:
    """A stored value as the field's type (design 8.2): an enum's text is its member, and a time
    is in UTC, whatever the driver gives. The rest the driver gives as is."""
    if column.type.kind == "timestamptz" and isinstance(stored, datetime):
        return stored.astimezone(UTC)
    members = column.type.enum
    if members is None or stored is None:
        return stored
    try:
        return members(stored)
    except Exception as error:  # an ``_missing_`` of the user may raise anything
        raise DatabaseError(
            f"{info.cls.__qualname__}.{'.'.join(column.path)} holds a value that is no member of "
            f"{members.__qualname__}",
            sqlstate=None,
            usecase=usecase,
            entity=info.cls,
            field=".".join(column.path),
            hint="add the member, or correct the stored rows",
        ) from error


def _usage(record: UsecaseRecord, load: ParameterLoad, message: str, hint: str) -> UsageError:
    return UsageError(
        message, usecase=record.name, entity=load.entity, location=record.location, hint=hint
    )
