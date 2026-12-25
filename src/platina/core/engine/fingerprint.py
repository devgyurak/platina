"""What tells two calls apart that carry one idempotency key (design 4.6, #58).

Equal arguments give the same bytes in every process: nothing here depends on a ``hash()``, on the
order of a set or on where a ``datetime`` was written down. The first byte is the version of this
encoding, so that a release that changes it can still tell a stored one.
"""

import dataclasses
import enum
import hashlib
import json
from collections.abc import Mapping, Sequence, Set
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Final, cast
from uuid import UUID

from platina.core.errors import UsageError
from platina.core.schema.types import is_entity_class, is_value_class
from platina.core.snapshot.storage import RefRow, state_of

VERSION: Final = b"\x01"

type _Json = str | list[_Json]


class _NoForm(Exception):
    """A value of a type that has no canonical form."""


def fingerprint(usecase: str, arguments: Mapping[str, object], /) -> bytes:
    """Of the use case and its bound arguments; a ``UsageError`` for one without a canonical form."""
    named: list[_Json] = []
    for name, value in sorted(arguments.items()):
        try:
            named.append([name, _form(value)])
        except _NoForm as error:
            raise UsageError(
                f"the argument {name} holds a {error}, which a run with an idempotency key cannot "
                "compare with that of an earlier run",
                usecase=usecase,
                hint="pass plain values, refs, enums, `@value` objects or dataclasses of them",
            ) from None
    text = json.dumps([usecase, named], ensure_ascii=True, separators=(",", ":"))
    return VERSION + hashlib.sha256(text.encode()).digest()


def _form(value: object) -> _Json:
    match value:
        case None:
            return "none"
        case enum.Enum():
            return ["enum", _name(type(value)), value.name]
        case bool():
            return ["bool", str(value)]
        case int():
            return ["int", str(int(value))]
        case float():
            return ["float", repr(float(value) + 0.0)]  # -0.0 equals 0.0
        case Decimal():
            return ["decimal", _decimal(value)]
        case str():
            return ["str", str(value)]
        case bytes():
            return ["bytes", value.hex()]
        case UUID():
            return ["uuid", str(value)]
        case datetime():
            aware = value.utcoffset() is not None
            return ["datetime", (value.astimezone(UTC) if aware else value).isoformat()]
        case time():
            offset = value.utcoffset()
            if offset is None:
                return ["time", value.isoformat()]
            since = datetime.combine(date.min, value.replace(tzinfo=None)) - datetime.min - offset
            return ["utc time", str(since // timedelta(microseconds=1))]
        case date():
            return ["date", value.isoformat()]
        case timedelta():
            return ["timedelta", str(value // timedelta(microseconds=1))]
        case list() | tuple():
            return ["list", *map(_form, cast("Sequence[object]", value))]
        case Set():
            return ["set", *_sorted([_form(one) for one in cast("Set[object]", value)])]
        case Mapping():
            pairs = cast("Mapping[object, object]", value).items()
            return ["map", *_sorted([[_form(key), _form(one)] for key, one in pairs])]
        case _:
            return _record(value)


def _record(value: object) -> _Json:
    cls = type(value)
    if is_entity_class(cls):
        state = state_of(value)
        if isinstance(state, RefRow):
            version = _form(state.expected_version)
            return ["ref", _name(cls), state.column.name, _form(state.value), version]
    elif is_value_class(cls):
        return ["record", _name(cls), *([name, _form(one)] for name, one in vars(value).items())]
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields = [one.name for one in dataclasses.fields(value)]
        return ["record", _name(cls), *([name, _form(getattr(value, name))] for name in fields)]
    raise _NoForm(cls.__qualname__)


def _name(cls: type[object]) -> str:
    return f"{cls.__module__}.{cls.__qualname__}"


def _sorted(forms: list[_Json]) -> list[_Json]:
    return sorted(forms, key=json.dumps)


def _decimal(value: Decimal) -> str:
    """The number without trailing zeros: 1.0 and 1.00 are equal. ``normalize`` would round."""
    sign, digits, exponent = value.as_tuple()
    if not isinstance(exponent, int):
        return str(value)
    text = "".join(map(str, digits))
    kept = text.rstrip("0")
    if not kept:
        return "0"
    return f"{'-' if sign else ''}{kept.lstrip('0')}e{exponent + len(text) - len(kept)}"
