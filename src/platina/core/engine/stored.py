"""What a run with an idempotency key keeps for the runs that repeat it (design 4.5, 4.6): the
returned value, as JSON that gives back an equal value of the same type, and the created keys."""

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Final, cast
from uuid import UUID

from platina.core.engine.result import CreatedKeys
from platina.core.errors import UsageError

_TO_TEXT: Final[Mapping[type[object], Callable[[Any], str]]] = {
    int: str,
    float: repr,
    Decimal: str,
    bytes: bytes.hex,
    UUID: str,
    datetime: datetime.isoformat,
    date: date.isoformat,
    time: time.isoformat,
    timedelta: lambda value: str(value // timedelta(microseconds=1)),
}
_FROM_TEXT: Final[Mapping[str, Callable[[str], object]]] = {
    "int": int,
    "float": float,
    "Decimal": Decimal,
    "bytes": bytes.fromhex,
    "UUID": UUID,
    "datetime": datetime.fromisoformat,
    "date": date.fromisoformat,
    "time": time.fromisoformat,
    "timedelta": lambda text: timedelta(microseconds=int(text)),
}


def stored(value: object, usecase: str, /) -> str:
    """The JSON of ``run_result``, to which the database adds the created keys; a ``UsageError`` for
    a value that could not come back."""
    try:
        packed = pack(value, _no_other)
    except (TypeError, ValueError, RecursionError) as error:
        what = (
            error if isinstance(error, TypeError) else "value that is too large or nested too deep"
        )
        raise UsageError(
            f"the use case returned a {what}, which cannot be stored for a repeated request",
            usecase=usecase,
            hint="with an idempotency key, return plain values (numbers, text, UUIDs, dates) and "
            "lists, tuples or dicts of them",
        ) from None
    return json.dumps({"value": packed}, separators=(",", ":"))


def restored(text: str, /) -> tuple[object, CreatedKeys]:
    """The value and the created keys ``stored`` was given."""
    found = json.loads(text)
    created = tuple((name, tuple(keys)) for name, keys in found.get("created", ()))
    return unpack(found["value"], _no_kind), created


def _no_other(value: object) -> object:
    raise TypeError(type(value).__qualname__)


def _no_kind(kind: str, rest: Sequence[Any]) -> object:
    raise KeyError(kind)


def pack(value: object, other: Callable[[object], object], /) -> object:
    """JSON that :func:`unpack` reads back, or a ``TypeError`` that names what has none. JSON's own ``null``, booleans and text as they are, anything else as ``[type, ...]``. The
    exact type decides, because an ``enum`` member would come back as its text; an ``Id`` is a
    plain ``UUID`` at run time and comes back as one. ``other`` packs what has another type, as a
    list with a kind of its own first."""
    cls = UUID if isinstance(value, UUID) else _class_of(value)
    if value is None or isinstance(value, bool):
        return value
    if cls is str:
        text = cast("str", value)
        if "\x00" in text or not _encodable(text):
            raise TypeError("text that PostgreSQL cannot hold")
        return text
    if cls is list or cls is tuple:
        return [cls.__name__, *(pack(one, other) for one in cast("list[object]", value))]
    if cls is dict:
        pairs = cast("dict[object, object]", value).items()
        return ["dict", *([pack(key, other), pack(one, other)] for key, one in pairs)]
    to_text = _TO_TEXT.get(cls)
    if to_text is None:
        return other(value)
    return [cls.__name__, to_text(cast("Any", value))]


def _class_of(value: object) -> type[object]:
    return type(value)


def _encodable(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def unpack(packed: Any, other: Callable[[str, Sequence[Any]], object], /) -> object:
    """The value :func:`pack` was given. ``other`` gets a kind it does not know, and what follows
    it."""
    if not isinstance(packed, list):
        return packed
    kind, *rest = cast("Sequence[Any]", packed)
    match kind:
        case "list":
            return [unpack(one, other) for one in rest]
        case "tuple":
            return tuple(unpack(one, other) for one in rest)
        case "dict":
            return {unpack(key, other): unpack(one, other) for key, one in rest}
        case _ if kind in _FROM_TEXT:
            return _FROM_TEXT[kind](rest[0])
        case _:
            return other(kind, rest)
