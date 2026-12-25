"""Seal's checks of the use cases of a ``Registry`` (design 4.5, 8.2).

:func:`seal_usecases` is pure: it evaluates the annotations of each use case and gives the records
the engine runs, by registry name. It raises ``SealError`` at the first violation, in registry
order, then parameter order:

- every parameter has an annotation that evaluates, with no quoted type left;
- an injected type (``Now``) and a dependent load have the default ``INJECTED``, and no other
  parameter has it;
- a declared class a parameter names is part of the registry (ADR-0014 point 6);
- two use cases have two names: the name finds the record, and is what an outbox command keeps.

The loads of a use case are checked in ``seal_loads``; each record has the plan of their stages.
"""

import annotationlib
import dataclasses
import enum
import inspect
import types
import typing
from collections.abc import Mapping
from functools import partial
from typing import Any, NoReturn

from platina.core.errors import SealError
from platina.core.model import annotations
from platina.core.model.functions import registry_name
from platina.core.model.locations import location_of
from platina.core.model.registry import Registry
from platina.core.model.seal_loads import (
    LoadedParameter,
    read_parameter,
    seal_plan,
    seal_repositories,
)
from platina.core.model.usecases import Usecase, invoke
from platina.core.plan.injected import InjectedKind, InjectedType, is_injected
from platina.core.plan.usecases import ParameterInfo, UsecaseRecord
from platina.core.schema.entities import EntityMap
from platina.core.schema.types import is_event_class, is_value_class


def seal_usecases(registry: Registry, entities: EntityMap, /) -> Mapping[str, UsecaseRecord]:
    """The record of every use case in ``registry``, by registry name; ``entities`` is the
    registry's sealed map."""
    seal_repositories(registry, entities)
    records: dict[str, UsecaseRecord] = {}
    for declared in registry.usecases:
        record = _record(registry, entities, declared)
        other = records.get(record.name)
        if other is not None:
            _fail(
                declared,
                f"two use cases are named {record.name}",
                "give each a name of its own at module level: the name is how a run and an "
                "outbox command find it",
                details=(("Also", _place(other)),),
            )
        records[record.name] = record
    return types.MappingProxyType(records)


def _record(registry: Registry, entities: EntityMap, declared: Usecase[...]) -> UsecaseRecord:
    function = declared.__platina_function__
    evaluated = _annotations(declared)
    parameters = [
        _parameter(registry, declared, parameter, evaluated)
        for parameter in declared.__platina_signature__.parameters.values()
    ]
    return UsecaseRecord(
        name=registry_name(function),
        location=location_of(function),
        options=declared.__platina_options__,
        parameters=tuple(info for info, _ in parameters),
        loads=seal_plan(declared, entities, [loaded for _, loaded in parameters]),
        invoke=partial(invoke, declared),
        defaults=types.MappingProxyType(_defaults(declared)),
        classes=types.MappingProxyType(_classes([info.annotation for info, _ in parameters])),
    )


def _defaults(declared: Usecase[...]) -> dict[str, object]:
    return {
        name: parameter.default
        for name, parameter in declared.__platina_signature__.parameters.items()
        if parameter.default is not parameter.empty and not is_injected(parameter.default)
    }


def _classes(named: list[object]) -> dict[str, type[object]]:
    """The entities, enums, ``@value`` classes and dataclasses that ``named`` annotations name, with
    those the fields of an object name."""
    found: dict[str, type[object]] = {}
    seen: set[int] = set()
    while named:
        resolved = annotations.resolved(named.pop())
        if id(resolved) in seen or typing.get_origin(resolved) is typing.Literal:
            continue
        seen.add(id(resolved))
        named.extend(typing.get_args(resolved))
        if not isinstance(resolved, type):
            continue
        tp: type[object] = resolved
        holds_fields = is_value_class(tp) or dataclasses.is_dataclass(tp)
        if holds_fields or annotations.is_entity(tp) or issubclass(tp, enum.Enum):
            found[f"{tp.__module__}.{tp.__qualname__}"] = tp
        if holds_fields:
            named.extend(_field_types(tp))
    return found


def _field_types(cls: type[object]) -> list[object]:
    """Those that can be evaluated; an object with another field cannot be stored for later."""
    return [
        held
        for base in cls.__mro__
        for held in annotationlib.get_annotations(
            base, format=annotationlib.Format.FORWARDREF
        ).values()
    ]


def _annotations(declared: Usecase[...]) -> dict[str, Any]:
    function = declared.__platina_function__
    try:
        return annotationlib.get_annotations(function, format=annotationlib.Format.VALUE)
    except Exception as exc:  # any failure to evaluate is the declaration's
        name = exc.name if isinstance(exc, NameError) else None
        _fail(
            declared,
            f"{declared.__qualname__}: an annotation cannot be evaluated: it raised "
            f"{type(exc).__name__}: {exc}",
            f"define or import {name} in {function.__module__}"
            if name
            else "make the annotation evaluate",
            cause=exc,
        )


def _parameter(
    registry: Registry,
    declared: Usecase[...],
    parameter: inspect.Parameter,
    evaluated: dict[str, Any],
) -> tuple[ParameterInfo, LoadedParameter]:
    name = parameter.name
    label = f"{declared.__qualname__}'s parameter {name}"
    if name not in evaluated:
        _fail(
            declared,
            f"{label} has no annotation",
            "annotate it: the type says what the run loads or takes",
        )
    annotation = evaluated[name]

    def alias_failed(alias: str, exc: Exception) -> NoReturn:
        _fail(
            declared,
            f"{label}: the type alias {alias} cannot be evaluated: it raised "
            f"{type(exc).__name__}: {exc}",
            "define the names the alias uses",
            cause=exc,
        )

    quoted = annotations.quoted_type(annotation, alias_failed)
    if quoted is not None:
        _fail(
            declared,
            f"{label} quotes a type inside its annotation ({quoted!r})",
            "remove the quotes or the `from __future__ import annotations`: annotations are "
            "evaluated lazily, so a name defined later needs neither",
        )
    registered = {*registry.entities, *registry.values, *registry.events}
    for cls in _declared(annotation):
        if cls not in registered:
            _fail(
                declared,
                f"{label} is a {cls.__qualname__}, which is not part of the app",
                f"declare {cls.__qualname__} at module level: a nested or function-local class "
                "is never collected, even when its module is listed"
                if "." in cls.__qualname__
                else f"list its module, {cls.__module__!r}, in App(modules=[...])",
                entity=cls,
            )
    loaded = read_parameter(declared, name, annotation)
    form = loaded.dependent
    injected = _injected(annotation)
    written = inspect.formatannotation(annotation)
    if injected is not None and not is_injected(parameter.default):
        _fail(
            declared,
            f"{label} is filled by the runner but does not default to INJECTED",
            f"write `{name}: {written} = INJECTED`; bind and app.run never take it",
        )
    if form is not None and not is_injected(parameter.default):
        lacks = parameter.default is parameter.empty
        _fail(
            declared,
            f"{label} is filled by a dependent load ({form}) but "
            f"{'has no default' if lacks else 'does not default to INJECTED'}",
            f"write {name}: {written} = INJECTED (the runner fills it; bind and app.run never "
            "take it)",
        )
    if injected is None and form is None and is_injected(parameter.default):
        _fail(
            declared,
            f"{label} defaults to INJECTED, but the runner does not fill a {written}",
            "remove the default, or declare an injected type (`Now`) or a dependent load",
        )
    if injected is None and _has_injected_inside(annotation):
        _fail(
            declared,
            f"{label} has an injected type inside its annotation, {written}",
            f"write `{name}: Now = INJECTED`: a time that the caller binds would be the same at "
            "every retry; for a time of the caller, use `datetime`",
        )
    return ParameterInfo(name, annotation, injected or ("load" if form else None)), loaded


def _injected(annotation: object) -> InjectedKind | None:
    for item in annotations.metadata(annotation):
        if isinstance(item, InjectedType):
            return item.kind
    return None


def _has_injected_inside(annotation: object) -> bool:
    return any(_injected(part) is not None for part in annotations.parts(annotation))


def _declared(annotation: object) -> tuple[type, ...]:
    """The entity, value and event classes ``annotation`` names, also inside a union, a collection
    or ``Id[E]``."""
    return tuple(
        part
        for part in annotations.parts(annotation)
        if isinstance(part, type)
        and (annotations.is_entity(part) or is_value_class(part) or is_event_class(part))
    )


def _place(record: UsecaseRecord) -> str:
    where = record.location
    return record.name if where is None else f"{where.file}:{where.line}  ({where.function})"


def _fail(
    declared: Usecase[...],
    message: str,
    hint: str,
    *,
    entity: type[object] | None = None,
    details: tuple[tuple[str, str], ...] = (),
    cause: Exception | None = None,
) -> NoReturn:
    function = declared.__platina_function__
    raise SealError(
        message,
        usecase=registry_name(function),
        entity=entity,
        location=location_of(function),
        hint=hint,
        details=details,
    ) from cause
