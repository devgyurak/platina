"""Seal's checks of the projections of a ``Registry`` (design 4.10, 8.2, 8.4; ADR-0018).

:func:`seal_projections` is pure and gives the records the engine runs. It raises
``SealError`` at the first violation, in registry order:

- the event and the read model are part of the app, and the body takes the event alone;
- the read model's key is ``pk(generated="projection")``, and every such entity has a projection;
- the key of an inline projection is a field of the event with the ID of an entity, or the
  declaration gives the reason for a hot one; every key has the type of the read model's key;
- a new row of the read model has a value for every column the event may not write, and no rule
  that an increment on its own could break.
"""

import inspect
import types
import typing
from collections import defaultdict
from collections.abc import Callable, Mapping
from typing import Any, Final, NoReturn

from platina.core.errors import SealError, UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.annotations import resolved
from platina.core.model.checks import declared_type
from platina.core.model.fields import NO_DEFAULT, column_ref, is_column, is_field
from platina.core.model.functions import registry_name
from platina.core.model.layout import layout_of
from platina.core.model.locations import location_of
from platina.core.model.messages import type_name
from platina.core.model.projections import Projection
from platina.core.model.registry import Registry
from platina.core.plan.projections import ProjectionRecord, SealedProjections
from platina.core.schema import mapping
from platina.core.schema.entities import ColumnInfo, EntityInfo, EntityMap
from platina.core.schema.types import Id

type _Declared = Projection[Any, Any]

_ZERO: Final[Mapping[type, object]] = {number: number(0) for number in mapping.NUMBERS}


def seal_projections(registry: Registry, entities: EntityMap, /) -> SealedProjections:
    """The records of the projections in ``registry``; ``entities`` is its sealed map."""
    found: dict[type[object], list[ProjectionRecord]] = defaultdict(list)
    consumed: list[ProjectionRecord] = []
    names: set[str] = set()
    for declared in registry.projections:
        record = _record(registry, entities, declared)
        if record.name in names:
            _fail(
                declared,
                f"two projections are named {record.name}",
                "give each a name of its own at module level",
            )
        names.add(record.name)
        (found[record.event] if declared.__platina_mode__ == "inline" else consumed).append(record)
    written = {one.__platina_into__ for one in registry.projections}
    for info in entities.entities:
        if _by_projection(info) and info.cls not in written:
            raise SealError(
                f"{info.cls.__qualname__}'s key is given by a projection, and no projection is "
                "into it",
                entity=info.cls,
                field=info.key,
                hint=f"declare `@projection(on=..., into={info.cls.__name__}, key=...)`, or list "
                "its module in App(modules=[...])",
            )
    inline = types.MappingProxyType({event: tuple(records) for event, records in found.items()})
    return SealedProjections(inline, tuple(consumed))


def _record(registry: Registry, entities: EntityMap, declared: _Declared) -> ProjectionRecord:
    label = declared.__qualname__
    mode: str = declared.__platina_mode__
    if mode not in ("inline", "async"):
        _fail(
            declared,
            f"projection {label} has mode={mode!r}",
            '`mode="async"` writes the read model after the commit; leave it out for "inline"',
        )
    event: type[object] = declared.__platina_event__
    if event not in registry.events:
        _fail(
            declared,
            f"projection {label} is on {_label(event)}, which is not an event of the app",
            "name an @event class, and list its module in App(modules=[...])",
        )
    _check_signature(declared)
    target = _target(registry, entities, declared)
    return ProjectionRecord(
        name=registry_name(declared.__platina_function__),
        location=location_of(declared.__platina_function__),
        event=event,
        target=target,
        starts=_starts(declared, target),
        key=_key(declared, target),
        invoke=declared,
    )


def _check_signature(declared: _Declared) -> None:
    function = declared.__platina_function__
    try:
        inspect.signature(function).bind(object())
    except TypeError:
        _fail(
            declared,
            f"projection {declared.__qualname__} does not take the event as its one argument",
            f"`def {function.__name__}(event: {declared.__platina_event__.__name__}) -> Ops[...]`",
        )


# --------------------------------------------------------------------------- the read model


def _target(registry: Registry, entities: EntityMap, declared: _Declared) -> EntityInfo:
    into: type[object] = declared.__platina_into__
    if into not in registry.entities:
        _fail(
            declared,
            f"projection {declared.__qualname__} is into {_label(into)}, which is not an entity "
            "of the app",
            "name an Entity subclass, and list its module in App(modules=[...])",
        )
    info = entities.entity(into)
    name = into.__qualname__
    if not _by_projection(info):
        _fail(
            declared,
            f"projection {declared.__qualname__} is into {name}, whose key a use case gives",
            f'declare `{info.key}: Col[...] = pk(generated="projection")`: only projections add '
            "rows to a read model",
            field=info.key,
        )
    if info.invariants or info.checks:
        rule = "an @invariant" if info.invariants else "a Check"
        _fail(
            declared,
            f"{name} has {rule}, and is written by projection {declared.__qualname__}",
            "PostgreSQL checks an upsert's new row before it finds the old one, so an increment "
            "alone would have to pass; check the rule in the use case that emits the event",
        )
    return info


def _starts(declared: _Declared, target: EntityInfo) -> tuple[tuple[ColumnInfo, object], ...]:
    """What the columns of a new row hold that its first event does not write."""
    starts: list[tuple[ColumnInfo, object]] = []
    for column in target.columns:
        if column.role in ("pk", "version"):
            continue
        default = _default(target, column)
        held = _value_class(target, column)
        zero = None if held is None else _ZERO.get(held)
        if zero is not None and default not in (NO_DEFAULT, None, 0):
            _fail(
                declared,
                f"{target.cls.__qualname__}.{'.'.join(column.path)} starts at {default!r}, and a "
                "projection adds to 0",
                "drop the default: a number of a read model starts at 0",
                field=column.path[0],
            )
        start = zero if default is NO_DEFAULT and not column.nullable else default
        if start is None or start is NO_DEFAULT:
            if column.nullable or column.server_default is not None:
                continue
            _fail(
                declared,
                f"{target.cls.__qualname__}.{'.'.join(column.path)} has no value in a new row "
                "whose event does not write it",
                "give it a default (`column(default=...)`), or declare it `Col[T | None]`",
                field=column.path[0],
            )
        starts.append((column, start))
    return tuple(starts)


def _default(target: EntityInfo, column: ColumnInfo) -> object:
    if column.embedded is None:
        layout = layout_of(target.cls)
        return layout.specs[layout.names.index(column.name)].default
    field = column.embedded.__dict__[column.path[1]]
    return field.spec().default if is_field(field) else NO_DEFAULT


def _value_class(target: EntityInfo, column: ColumnInfo) -> type | None:
    owner, name = (
        (target.cls, column.path[0])
        if column.embedded is None
        else (column.embedded, column.path[1])
    )
    return mapping.value_class(_declared_as(owner, name))


# --------------------------------------------------------------------------- the key


def _key(declared: _Declared, target: EntityInfo) -> Callable[[object], object]:
    """What gives the key of the row for an event."""
    key: object = declared.__platina_key__
    mode = declared.__platina_mode__
    label = f"the key of {mode} projection {declared.__qualname__}"
    reason = declared.__platina_hot__
    if reason is not None and (not isinstance(reason, str) or not reason.strip()):  # pyright: ignore[reportUnnecessaryIsInstance]
        _fail(
            declared,
            f"{label} has allow_hot_key={reason!r}, which is no reason",
            'write down why the key may be hot: `allow_hot_key="a few orders a day"`',
        )
    if reason is not None and mode == "async":
        _fail(
            declared,
            f"{label} has an allow_hot_key",
            "leave it out: one consumer writes the read model, and no run waits for a row",
        )
    may_be_hot = reason is not None or mode == "async"
    wanted = _declared_as(target.cls, target.key)
    if not is_column(key):
        if not callable(key):
            _fail(declared, f"{label} is {_label(key)}", "name a field of the event")
        if not may_be_hot:
            _hot(declared, f"{label} is a function of the event, not an entity ID")
        held = mapping.value_class(wanted)

        def computed(event: object) -> object:
            found: object = key(event)
            if held is None or not mapping.accepts(held, found):
                raise UsageError(
                    f"{label} is {found!r}, and {target.cls.__qualname__}.{target.key} is "
                    f"{type_name(wanted)}",
                    entity=target.cls,
                    field=target.key,
                    location=location_of(declared.__platina_function__),
                    hint="return a key for every event the body writes a row for",
                )
            return found

        return computed
    ref = column_ref(key)
    if ref.owner is not declared.__platina_event__ or ref.part is not None:
        _fail(
            declared,
            f"{label} is {ref.owner.__qualname__}.{ref.name}, not a field of "
            f"{declared.__platina_event__.__qualname__}",
            "name a field of the event the projection is on",
        )
    given = _declared_as(ref.owner, ref.name)
    if given != wanted:
        _fail(
            declared,
            f"{label} is {type_name(given)}, and {target.cls.__qualname__}.{target.key} is "
            f"{type_name(wanted)}",
            "declare both with one type, which is never NULL: "
            f"`{target.key}: Col[{type_name(mapping.without_none(given)[0])}] = "
            'pk(generated="projection")`',
            field=target.key,
        )
    if not may_be_hot and not _is_id(given):
        _hot(declared, f"{label} is not an entity ID ({type_name(given)})")

    def held_by(event: object) -> object:
        return vars(event)[ref.name]

    return held_by


def _hot(declared: _Declared, message: str) -> NoReturn:
    _fail(
        declared,
        message,
        "runs that write one row wait for each other: write it after the commit with "
        '`mode="async"`, or state why it may take every write, `allow_hot_key="reason"`',
    )


# --------------------------------------------------------------------------- helpers


def _by_projection(info: EntityInfo) -> bool:
    return info.column(info.key).generated == "projection"


def _declared_as(owner: type[object], name: str) -> Any:
    return declared_type(ColumnRef(owner, name), operation="seal()")


def _is_id(declared: object) -> bool:
    """``Id[E]``, never NULL."""
    base, nullable = mapping.without_none(declared)
    return not nullable and typing.get_origin(resolved(base)) is Id


def _class(value: object) -> type[object] | None:
    return value if isinstance(value, type) else None


def _label(value: object) -> str:
    return value.__qualname__ if isinstance(value, type) else type(value).__qualname__


def _fail(declared: _Declared, message: str, hint: str, field: str | None = None) -> NoReturn:
    raise SealError(
        message,
        entity=_class(declared.__platina_into__),
        field=field,
        location=location_of(declared.__platina_function__),
        hint=hint,
    )
