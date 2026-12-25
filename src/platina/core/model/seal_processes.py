"""Seal's checks of the ``@process`` handlers of a ``Registry`` (design 4.10, ADR-0021).

:func:`seal_processes` is pure. It raises ``SealError`` at the first violation, in registry order:

- the events are part of the app, each named once, and the first parameter is annotated with them;
- every other parameter is a ``ProcessContext`` or a class that ``app.provide`` can make, without
  a default, because the worker fills it;
- two handlers have two names: the name finds the jobs of a handler.
"""

import annotationlib
import inspect
import typing
from collections.abc import Sequence
from typing import Any, NoReturn

from platina.core.errors import SealError
from platina.core.model.annotations import resolved
from platina.core.model.functions import registry_name
from platina.core.model.locations import location_of
from platina.core.model.processes import Process
from platina.core.model.registry import Registry
from platina.core.plan.processes import ProcessContext, ProcessParameter, ProcessRecord
from platina.core.schema.mapping import members

type _Declared = Process[Any, ...]


def seal_processes(registry: Registry, /) -> tuple[ProcessRecord, ...]:
    """The records of the handlers in ``registry``."""
    found: dict[str, ProcessRecord] = {}
    for declared in registry.processes:
        record = _record(registry, declared)
        if record.name in found:
            _fail(
                declared,
                f"two handlers are named {record.name}",
                "give each a name of its own at module level",
            )
        found[record.name] = record
    return tuple(found.values())


def _record(registry: Registry, declared: _Declared) -> ProcessRecord:
    label = declared.__qualname__
    events = declared.__platina_events__
    for event in events:
        if event not in registry.events:
            _fail(
                declared,
                f"@process {label} is on {_name(event)}, which is not an event of the app",
                "name @event classes, and list their modules in App(modules=[...])",
            )
    if not events or len(set(events)) < len(events):
        _fail(
            declared,
            f"@process {label} names {'one event twice' if events else 'no event'}",
            "`@process(on=(PaymentRequested, PaymentCancelled))`",
        )
    first, *others = _parameters(declared)
    _check_event(declared, first, events)
    return ProcessRecord(
        name=registry_name(declared.__platina_function__),
        location=location_of(declared.__platina_function__),
        events=events,
        parameters=tuple(_parameter(declared, *one) for one in others),
        timeout=declared.__platina_timeout__,
        retry=declared.__platina_retry__,
        invoke=declared,
    )


def _parameters(declared: _Declared) -> Sequence[tuple[inspect.Parameter, object]]:
    """The parameters and their annotations."""
    function = declared.__platina_function__
    try:
        annotations = annotationlib.get_annotations(function, format=annotationlib.Format.VALUE)
    except Exception as error:  # any failure to evaluate is the declaration's
        _fail(
            declared,
            f"@process {declared.__qualname__}: an annotation cannot be evaluated: it raised "
            f"{type(error).__name__}: {error}",
            f"define or import the name in {function.__module__}",
            error,
        )
    signature = inspect.signature(function, annotation_format=annotationlib.Format.STRING)
    found = [(one, annotations.get(one.name)) for one in signature.parameters.values()]
    if not found:
        _fail(declared, f"@process {declared.__qualname__} takes no event", _FIRST)
    return found


_FIRST = "the event is the first parameter: `async def approve(e: PaymentRequested, ...)`"


def _check_event(
    declared: _Declared,
    first: tuple[inspect.Parameter, object],
    events: tuple[type[object], ...],
) -> None:
    parameter, annotation = first
    by_position = parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
    named = () if annotation is None else members(annotation)
    if not by_position or set(named) != set(events):
        wanted = " | ".join(one.__name__ for one in events)
        _fail(
            declared,
            f"@process {declared.__qualname__}'s first parameter, {parameter.name}, is not "
            "annotated with the event(s) it is on",
            f"`{parameter.name}: {wanted}`",
        )


def _parameter(
    declared: _Declared, parameter: inspect.Parameter, annotation: object
) -> ProcessParameter:
    label = f"@process {declared.__qualname__}'s parameter {parameter.name}"
    if parameter.kind not in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY):
        _fail(declared, f"{label} cannot be filled by its name", "declare every parameter by name")
    if parameter.default is not parameter.empty:
        _fail(declared, f"{label} has a default", "leave it out: the worker fills the parameter")
    wants = None if annotation is None else resolved(annotation)
    if wants is ProcessContext:
        return ProcessParameter(parameter.name, "context")
    if not isinstance(wants, type) or typing.get_origin(wants) is not None:
        _fail(
            declared,
            f"{label} is not annotated with a class",
            "annotate it with ProcessContext, or with the class given to `app.provide(...)`",
        )
    return ProcessParameter(parameter.name, wants)


def _name(value: object) -> str:
    return value.__qualname__ if isinstance(value, type) else type(value).__qualname__


def _fail(declared: _Declared, message: str, hint: str, cause: Exception | None = None) -> NoReturn:
    function = declared.__platina_function__
    raise SealError(
        message, usecase=registry_name(function), location=location_of(function), hint=hint
    ) from cause
