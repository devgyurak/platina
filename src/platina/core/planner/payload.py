"""An event as the log keeps it: a JSON object with a member per field (design 8.4, ADR-0018).

The sealed ``EventInfo`` decides how a value is written and read back, never the value itself, so
the text needs no tags and another program can read it. What JSON cannot hold exactly is text: a
``Decimal``, a time in UTC, a UUID.
"""

import json
import math
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from types import MappingProxyType
from typing import Any, Final, cast
from uuid import UUID

from platina.core.errors import UsageError
from platina.core.schema.entities import EventField, EventInfo
from platina.core.schema.mapping import ColumnKind, accepts, mismatch_hint, mismatch_message
from platina.core.snapshot.ids import is_fallback_id


def _number(value: float) -> object:
    """JSON has no infinity and no NaN."""
    return float(value) if math.isfinite(value) else repr(float(value))


_WRITE: Final[Mapping[ColumnKind, Callable[[Any], object]]] = MappingProxyType(
    {
        "bigint": int,
        "double": _number,
        "numeric": str,
        "text": str.__str__,
        "varchar": str.__str__,
        "boolean": bool,
        "date": date.isoformat,
        "timestamptz": lambda value: value.astimezone(UTC).isoformat(),
        "uuid": str,
        "enum_text": lambda value: str.__str__(value.value),
    }
)
_READ: Final[Mapping[ColumnKind, Callable[[Any], object]]] = MappingProxyType(
    {
        "bigint": int,
        "double": float,
        "numeric": Decimal,
        "text": str,
        "varchar": str,
        "boolean": bool,
        "date": date.fromisoformat,
        "timestamptz": datetime.fromisoformat,
        "uuid": UUID,
    }
)


def payload_of(info: EventInfo, event: object, /) -> str:
    """The JSON of ``event``. The constructor checks no value, so this does: a ``UsageError``
    names the field that cannot be stored."""
    return json.dumps(
        _write(info.cls, info.fields, event), separators=(",", ":"), ensure_ascii=False
    )


def event_of(info: EventInfo, payload: str, /) -> object:
    """The event :func:`payload_of` was given."""
    return info.cls(**_read(info.fields, json.loads(payload)))


def _write(owner: type[object], fields: Sequence[EventField], record: object) -> dict[str, object]:
    held = vars(record)
    return {field.name: _value(owner, field, held[field.name]) for field in fields}


def _value(owner: type[object], field: EventField, value: object) -> object:
    if value is None and field.nullable:
        return None
    if not accepts(field.cls, value):
        raise UsageError(
            f"{owner.__qualname__}.{field.name} {mismatch_message(field.cls, value)}",
            entity=owner,
            field=field.name,
            hint=mismatch_hint(field.cls, value),
        )
    if field.type is None:
        return _write(field.cls, field.parts, value)
    if isinstance(value, UUID) and is_fallback_id(value):
        raise _refused(owner, field, "holds a test-only ID", "build the event from loaded rows")
    return _WRITE[field.type.kind](value)


def _refused(owner: type[object], field: EventField, what: str, hint: str) -> UsageError:
    label = f"{owner.__qualname__}.{field.name}"
    return UsageError(f"{label} {what}", entity=owner, field=field.name, hint=hint)


def _read(fields: Sequence[EventField], found: Mapping[str, Any]) -> dict[str, object]:
    return {field.name: _restored(field, found[field.name]) for field in fields}


def _restored(field: EventField, value: Any) -> object:
    if value is None:
        return None
    if field.type is None:
        return cast("Any", field.cls)(**_read(field.parts, value))
    if issubclass(field.cls, Enum):
        return field.cls(value)
    return _READ[field.type.kind](value)
