"""The arguments of a use case that runs later, as the job table keeps them (design 4.6, ADR-0021).

``then(pay.bind(...))`` is stored with the changes and read by a worker, perhaps one of the next
release. Plain values are written as ``stored`` writes a result. A ref, an enum member and an object
name their class, and only a class that the annotations of the use case name is built again: what
a table holds never decides which code runs.
"""

import dataclasses
import enum
import json
from collections.abc import Mapping, Sequence, Set
from typing import Any, Final, cast

from platina.core.changes.bound import Bound, bound_arguments
from platina.core.engine.result import entity_name
from platina.core.engine.stored import pack, unpack
from platina.core.errors import UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.plan.usecases import UsecaseRecord
from platina.core.schema.types import is_entity_class, is_value_class
from platina.core.snapshot.storage import RefRow, instance_of, state_of

_SETS: Final[Mapping[str, type[Set[object]]]] = {"set": set, "frozenset": frozenset}


def packed_arguments(bound: Bound, record: UsecaseRecord, by: str, /) -> str:
    """The JSON of the arguments of ``bound``, whose use case is ``record``; ``by`` is the use case
    that asks for it. A ``UsageError`` for one that could not come back."""
    found: dict[str, object] = {}
    for name, value in bound_arguments(bound).items():
        try:
            found[name] = pack(value, _packing(record.classes))
        except TypeError as error:
            raise UsageError(
                f"the argument {name} of {record.name} holds a {error}, which cannot be stored "
                "until it runs",
                usecase=by,
                location=record.location,
                hint="pass plain values, refs, enums, `@value` objects or dataclasses, of the "
                "classes that the parameter's annotation names",
            ) from None
    return json.dumps(found, separators=(",", ":"))


def unpacked_arguments(text: str, record: UsecaseRecord, /) -> dict[str, object]:
    """The arguments for ``record``. A parameter that the stored ones do not have gets its default;
    a ``UsageError`` when they do not fit the use case any more."""
    stored: dict[str, Any] = json.loads(text)
    wanted = [one.name for one in record.parameters if one.injected is None]
    strange = next((name for name in stored if name not in wanted), None)
    missing = next(
        (name for name in wanted if name not in stored and name not in record.defaults), None
    )
    if strange is not None or missing is not None:
        raise UsageError(
            f"the stored arguments have {strange}, which it does not take"
            if strange is not None
            else f"the stored arguments have no {missing}",
            usecase=record.name,
            location=record.location,
            hint="while a job waits, a parameter may only be added, with a default",
        )
    values = {name: record.defaults[name] for name in wanted if name not in stored}
    for name, packed in stored.items():
        try:
            values[name] = unpack(packed, _unpacking(record.classes))
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise UsageError(
                f"the stored argument {name} cannot be read: {type(error).__name__}: {error}",
                usecase=record.name,
                location=record.location,
                hint="while a job waits, the classes of its arguments keep their names and fields",
            ) from error
    return values


def _packing(classes: Mapping[str, type[object]]) -> Any:
    def other(value: object) -> object:
        cls = type(value)
        if cls in _SETS.values():
            packed = [pack(one, other) for one in cast("Set[object]", value)]
            return [cls.__name__, *sorted(packed, key=json.dumps)]
        name = entity_name(cls)
        if classes.get(name) is not cls:
            raise TypeError(cls.__qualname__)
        if isinstance(value, enum.Enum):
            return ["enum", name, value.name]
        if is_entity_class(cls):
            state = state_of(value)
            if not isinstance(state, RefRow):
                raise TypeError(cls.__qualname__)
            key = pack(state.value, other)
            return ["ref", name, state.column.name, key, state.expected_version]
        return ["object", name, *([key, pack(one, other)] for key, one in _fields(value).items())]

    return other


def _fields(value: object) -> Mapping[str, object]:
    cls = type(value)
    if is_value_class(cls):
        return vars(value)
    if not dataclasses.is_dataclass(cls):
        raise TypeError(cls.__qualname__)
    return {one.name: getattr(value, one.name) for one in dataclasses.fields(cls) if one.init}


def _unpacking(classes: Mapping[str, type[object]]) -> Any:
    def other(kind: str, rest: Sequence[Any]) -> object:
        if kind in _SETS:
            make: Any = _SETS[kind]
            return make(unpack(one, other) for one in rest)
        name, *held = rest
        cls: Any = classes[name]
        match kind:
            case "enum":
                return cls[held[0]]
            case "ref":
                column, key, version = held
                return instance_of(cls, RefRow(ColumnRef(cls, column), unpack(key, other), version))
            case "object":
                return cls(**{field: unpack(one, other) for field, one in held})
            case _:
                raise KeyError(kind)

    return other
