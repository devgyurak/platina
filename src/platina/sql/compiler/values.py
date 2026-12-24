"""What a value of a column is bound as (design 8.2, "The type mapping").

The driver chooses a parameter's type from the Python class of the value, and a list needs one
class for all of its items. So each value becomes the plain class of its column: an enum member
its value, an ``int`` in a ``float`` column a ``float``, a subclass of ``str`` or ``int`` the
class itself.
"""

from collections.abc import Callable, Mapping
from enum import Enum
from types import MappingProxyType
from typing import Any, Final

from platina.core.schema.mapping import ColumnKind

_PLAIN: Final[Mapping[ColumnKind, Callable[[Any], object]]] = MappingProxyType(
    {
        "bigint": int,
        "double": float,
        # Not ``str(value)``: for a ``class Color(str, Enum)`` that is the member's name.
        "text": str.__str__,
        "varchar": str.__str__,
    }
)


def bound(kind: ColumnKind, value: object, /) -> object:
    """``value`` as the driver gets it."""
    if value is None:
        return None
    if isinstance(value, Enum) and kind in ("enum_text", "enum_native"):
        return str.__str__(value.value)
    plain = _PLAIN.get(kind)
    return value if plain is None else plain(value)


def bound_all(kind: ColumnKind, values: Any, /) -> list[object]:
    """An array of values: a ``list``, because the driver binds a tuple as a composite."""
    return [bound(kind, value) for value in values]
