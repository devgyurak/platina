"""``Order.ref(id)`` and ``Order.stub(...)``: entities built without the constructor (#11).

A **ref** is a request to load a row. A **stub** is a loaded snapshot for a test (ADR-0010): it
needs no invocation, and what the test did not give is not made up. Only these have a value
without being given:

- a ``uuid7`` key and the UUID of a foreign key that is never NULL, from the fallback sequence
  (ADR-0002: never written to a database, the planner rejects them);
- a column with a declared default;
- the keys a relation fixes: ``Order.stub(user=user)`` has ``user_id == user.id``, and the
  children of a collection carry the key of the stub they are given to.

A child whose key has to be set so is a new object: ``order.items[0]`` is the child of this order,
and the stub that was passed in is unchanged. A key the test gave is never replaced: if it
contradicts the relation, that is an error.

Reading any other column is a ``UsageError`` that says to pass it, and reading a relation that was
not given is ``RelationNotLoaded``, as for a loaded row: a test never passes on a value nobody
chose. The keywords are not type-checked (#50), so names and values are checked here.
"""

import typing
from collections.abc import Mapping, Sequence
from dataclasses import replace
from uuid import UUID

from platina.core.errors import UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.checks import check_value, column_value_class, declared_type
from platina.core.model.fields import NO_DEFAULT, column_ref, is_column
from platina.core.model.instances import row_of
from platina.core.model.layout import Layout, layout_of
from platina.core.model.messages import field_label
from platina.core.model.relations import RelationSpec, related_class
from platina.core.schema.mapping import without_none
from platina.core.snapshot.ids import fallback_id
from platina.core.snapshot.storage import UNSET, LoadedRow, NewRow, RefRow, instance_of


def build_ref[E](cls: type[E], key: object, expected_version: object, /) -> E:
    """``Order.ref(id, expected_version=v)``."""
    layout = layout_of(cls)
    column = ColumnRef(cls, layout.names[layout.key])
    if key is None:
        raise UsageError(
            f"{cls.__qualname__}.ref() needs a key, not None",
            entity=cls,
            field=column.name,
            hint="a missing row has no ref: declare the use case parameter optional and pass None "
            "itself",
        )
    check_value(column, key, f"{cls.__qualname__}.ref()")
    if expected_version is None:
        return instance_of(cls, RefRow(column, key))
    if not any(spec.kind == "version" for spec in layout.specs):
        raise UsageError(
            f"{cls.__qualname__}.ref(expected_version=...) needs a version, and "
            f"{cls.__qualname__} has no version_column()",
            entity=cls,
            hint="declare one: `version: Col[int] = version_column()`",
        )
    if not isinstance(expected_version, int) or isinstance(expected_version, bool):
        raise UsageError(
            f"{cls.__qualname__}.ref(expected_version=...) takes an int, not "
            f"{type(expected_version).__qualname__}",
            entity=cls,
            hint="pass the version the caller read, e.g. from the If-Match header, as an int",
        )
    return instance_of(cls, RefRow(column, key, expected_version))


def build_stub[E](cls: type[E], given: Mapping[str, object], /) -> E:
    """``Order.stub(status=PENDING, items=[Item.stub()])``."""
    layout = layout_of(cls)
    _reject_unknown(cls, layout, given)
    values = {
        name: _given_value(ColumnRef(cls, name), given[name])
        for name in layout.names
        if name in given
    }
    singles = {
        name: _single(cls, name, given[name])
        for name, spec in layout.relations.items()
        if name in given and spec.kind == "many_to_one"
    }
    for name, target in singles.items():
        _fix_key(cls, name, layout.relations[name], target, values)
    filled = frozenset(name for name in layout.names if name not in values)
    for name, spec in zip(layout.names, layout.specs, strict=True):
        if name in filled:
            default = UNSET if spec.default is NO_DEFAULT else spec.default
            values[name] = _test_id(cls, layout, name) if default is UNSET else default
    row = tuple(values[name] for name in layout.names)
    key = row[layout.key]
    collections = {
        name: _collection(cls, name, spec, given[name], key)
        for name, spec in layout.relations.items()
        if name in given and spec.kind != "many_to_one"
    }
    token = object() if key is UNSET else None
    return instance_of(cls, LoadedRow(row, {**singles, **collections}, filled, token))


def _reject_unknown(cls: type[object], layout: Layout, given: Mapping[str, object]) -> None:
    known = (*layout.names, *layout.relations)
    unknown = [name for name in given if name not in known]
    if unknown:
        raise UsageError(
            f"{cls.__qualname__}.stub() got {unknown[0]!r}, which is not a field or relation of "
            f"{cls.__qualname__}",
            entity=cls,
            hint=f"{cls.__qualname__} has {', '.join(known)}",
        )


def _given_value(ref: ColumnRef, value: object) -> object:
    operation = f"{ref.owner.__qualname__}.stub({ref.name}=...)"
    if value is not None:
        check_value(ref, value, operation)
    elif not without_none(declared_type(ref, operation=operation))[1]:
        raise UsageError(
            f"{operation} got None, and {ref.owner.__qualname__}.{ref.name} is never NULL",
            entity=ref.owner,
            field=ref.name,
            hint="pass a value, or leave it out if the test does not read it",
        )
    return value


def _test_id(cls: type[object], layout: Layout, name: str) -> object:
    """A fallback ID for a client-generated key or a foreign key that must point somewhere;
    otherwise no value."""
    spec = layout.specs[layout.names.index(name)]
    if spec.kind == "pk":
        return fallback_id() if spec.generated == "uuid7" else UNSET
    if spec.kind != "fk":
        return UNSET
    ref = ColumnRef(cls, name)
    operation = f"{cls.__qualname__}.stub()"
    _, nullable = without_none(declared_type(ref, operation=operation))
    return UNSET if nullable or column_value_class(ref, operation) is not UUID else fallback_id()


# --------------------------------------------------------------------------- relations


def _single(cls: type[object], name: str, value: object) -> object:
    """The one related row of a ``many_to_one``, or ``None`` where the relation allows it."""
    target, nullable = related_class(cls, name)
    if value is None and nullable:
        return None
    return _loaded(cls, name, target, value)


def _loaded(cls: type[object], name: str, target: type[object], value: object) -> object:
    """``value``, after checking that it is a loaded row of ``target``."""
    label = f"{cls.__qualname__}.stub({name}=...)"
    if type(value) is not target:
        raise UsageError(
            f"{label} takes {target.__qualname__} stubs, not {type(value).__qualname__}",
            entity=cls,
            field=name,
            hint=f"build one with {target.__qualname__}.stub(...)",
        )
    if isinstance(row_of(value, f"{label} was given"), NewRow):
        raise UsageError(
            f"{label} takes loaded rows, and this {target.__qualname__} is new",
            entity=cls,
            field=name,
            hint=f"a loaded row holds loaded rows: build it with {target.__qualname__}.stub(...)",
        )
    return value


def _fix_key(
    cls: type[object],
    name: str,
    spec: RelationSpec,
    target: object,
    values: dict[str, object],
) -> None:
    """Give the foreign key of a ``many_to_one`` the related row's key; one given with another
    value contradicts the relation."""
    column = _target_ref(cls, name, spec)
    if column.owner is not cls:
        raise UsageError(
            f"{cls.__qualname__}.{name} names {field_label(column)}, which is not a column of "
            f"{cls.__qualname__}",
            entity=cls,
            field=name,
            hint=f"`via=` names the foreign key of {cls.__qualname__}",
        )
    key = None if target is None else _key_of(target)
    if column.name not in values:
        values[column.name] = key
    elif key is UNSET:
        raise _no_key(cls, column.name, type(target))
    elif values[column.name] != key:
        raise UsageError(
            f"{cls.__qualname__}.stub() got a {name} whose key is not the {column.name} it got",
            entity=cls,
            field=column.name,
            hint=f"pass {name} alone: it sets {column.name}",
        )


def _no_key(cls: type[object], field: str, parent: type[object]) -> UsageError:
    """A key was given, and the row it should be the key of has none (an identity key)."""
    layout = layout_of(parent)
    key = layout.names[layout.key]
    return UsageError(
        f"{cls.__qualname__}.{field} was given, but the {parent.__qualname__} stub it refers to "
        "has no key",
        entity=cls,
        field=field,
        hint=f"give the {parent.__qualname__} its key too: `{parent.__qualname__}.stub({key}=...)`",
    )


def _collection(
    cls: type[object], name: str, spec: RelationSpec, value: object, key: object
) -> tuple[object, ...]:
    """The children of a collection. Each carries the key of this row, as in a load; a child
    given another key is a mistake, and so is the same row twice."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise UsageError(
            f"{cls.__qualname__}.stub({name}=...) takes a list, not {type(value).__qualname__}",
            entity=cls,
            field=name,
            hint=f"pass the rows in a list: `{name}=[...]`",
        )
    items = typing.cast(Sequence[object], value)
    column = _target_ref(cls, name, spec)
    children = [_loaded(cls, name, column.owner, item) for item in items]
    if len({_identity(child) for child in children}) < len(children):
        raise UsageError(
            f"{cls.__qualname__}.stub({name}=...) got the same {column.owner.__qualname__} twice",
            entity=cls,
            field=name,
            hint="a loaded relation holds each row once",
        )
    return tuple(_child(cls, name, column, child, key) for child in children)


def _identity(entity: object) -> tuple[str, object]:
    key = _key_of(entity)
    return ("object", id(entity)) if key is UNSET else ("key", key)


def _child(cls: type[object], name: str, column: ColumnRef, child: object, key: object) -> object:
    layout = layout_of(column.owner)
    index = layout.names.index(column.name)
    row = _row(child)
    filled = row.stub or frozenset()
    if column.name in filled:
        values = (*row.values[:index], key, *row.values[index + 1 :])
        # Without a key of this row (an identity key) the child's is still not known.
        left = filled if key is UNSET else filled - {column.name}
        return instance_of(column.owner, replace(row, values=values, stub=left))
    if key is UNSET:
        raise _no_key(column.owner, column.name, cls)
    if row.values[index] != key:
        raise UsageError(
            f"{cls.__qualname__}.stub({name}=...) got a {column.owner.__qualname__} whose "
            f"{column.name} is another {cls.__qualname__}'s key",
            entity=column.owner,
            field=column.name,
            hint=f"leave {column.name} out: the {cls.__qualname__} sets it",
        )
    return child


def _target_ref(cls: type[object], name: str, spec: RelationSpec) -> ColumnRef:
    """The key column a relation specifier names, its lambda evaluated now."""
    try:
        column = spec.target()
    except (NameError, AttributeError) as error:
        raise UsageError(
            f"{cls.__qualname__}.{name} names a column that does not exist: {error}",
            entity=cls,
            field=name,
            hint="fix the lambda of the relation; its class must be defined before the first stub",
        ) from error
    if not is_column(column):
        raise UsageError(
            f"{cls.__qualname__}.{name} names {type(column).__qualname__}, not its key column",
            entity=cls,
            field=name,
            hint="return the column from the lambda: `lambda: Item.order_id`",
        )
    return column_ref(column)


def _key_of(entity: object) -> object:
    return _row(entity).values[layout_of(type(entity)).key]


def _row(entity: object) -> LoadedRow:
    """The row of an entity :func:`_loaded` accepted."""
    row = row_of(entity, "a related row was read")
    if isinstance(row, NewRow):
        raise TypeError("expected a loaded row")  # _loaded refuses a new one first
    return row
