"""The compile-cache key of an AST and the values it leaves out (design 10.6).

:func:`split` separates a node into its *structure*, a hashable key, and its bind values. Two
nodes that differ only in bound values have one key, so the SQL compiled for one serves the other.

What a cache over this key may rely on, and what it must keep (#16):

- **The compiled text may depend on the key only**, so on nothing about a bound value: not its
  type (two equal keys may bind an ``int`` and a ``float``), nor its size. A cast comes from the
  column's type.
- **The values always come from the node in hand**, never from the one that was compiled first, in
  the order of the fields, depth first. Text that names a value out of that order, or twice, keeps
  the index into :attr:`Split.values` for each placeholder.
- ``IN`` binds its values as one array: the number of values, zero included, does not change the
  text, so it is not part of the key.

Every field of a node takes part, under the node's own class, so a subclass of a node never shares
its key. Two nodes that compare equal but hold constants of different types (``0`` and ``False``)
have two keys, which costs a cache miss and never the wrong text. A field that breaks the node
rules (``nodes``) is a ``TypeError`` here: left in the key it would make a cache that never hits,
or one that serves the wrong text.
"""

import dataclasses
from dataclasses import dataclass
from enum import Enum
from types import NoneType
from typing import Final, TypeIs

from platina.core.expr.nodes import InValues, Node, Param
from platina.core.expr.refs import ColumnRef, RelationRef


class _Slot(Enum):
    """Stands in a key where a value is bound (an enum member: one object, also when copied)."""

    SLOT = "SLOT"

    def __repr__(self) -> str:
        return self.name


SLOT: Final = _Slot.SLOT

# No float: ``0.0 == -0.0``, and a key must tell apart what the text can tell apart.
_CONSTANTS = (str, bytes, int, NoneType, Enum, type, ColumnRef, RelationRef)


@dataclass(frozen=True, slots=True)
class Split:
    """``key``: the node without its values. ``values``: the bound values in the order of the
    fields, depth first; the values of an ``IN`` are one list, which the driver binds as an array
    (it would bind a tuple as a composite)."""

    key: object
    values: tuple[object, ...]


def split(node: Node, /) -> Split:
    """Split ``node`` into its cache key and its bind values."""
    values: list[object] = []
    return Split(_key(node, values), tuple(values))


def _key(node: object, values: list[object]) -> tuple[object, ...]:
    if not (isinstance(node, Node) and dataclasses.is_dataclass(node)):
        raise TypeError(f"{type(node).__qualname__} is not a dataclass deriving from Node")
    names = [field.name for field in dataclasses.fields(node)]
    return (type(node), *(_field(node, name, values) for name in names))


def _field(node: Node, name: str, values: list[object]) -> object:
    if isinstance(node, Param) and name == "value":
        values.append(node.value)
        return SLOT
    if isinstance(node, InValues) and name == "values":
        values.append(_bound(node.values))
        return SLOT
    return _part(getattr(node, name), values, f"{type(node).__qualname__}.{name}")


def _bound(params: object) -> list[object]:
    """The values of an ``IN``. Each is a plain ``Param``: the key holds nothing of an item, so a
    subclass with a field of its own would lose it."""
    if not _is_tuple(params):
        raise TypeError(
            f"InValues.values holds {type(params).__qualname__}; it is a tuple of Param"
        )
    bound: list[object] = []
    for item in params:
        if type(item) is not Param:
            name = type(item).__qualname__
            raise TypeError(f"InValues.values holds {name}; it is a tuple of Param")
        bound.append(item.value)
    return bound


def _part(value: object, values: list[object], field: str) -> object:
    """What ``value`` is in the key; ``field`` names it in an error."""
    if isinstance(value, Node):
        return _key(value, values)
    if _is_tuple(value):
        return tuple(_part(item, values, field) for item in value)
    if isinstance(value, _CONSTANTS):
        # With its type: ``1 == True``, and a StrEnum member equals its ``str``.
        return (type(value), value)
    raise TypeError(
        f"{field} holds {type(value).__qualname__}; a node's field holds nodes, tuples of nodes and "
        "constants of the statement's text, and a value to bind is a Param"
    )


# A bare ``isinstance`` narrows to ``tuple[Unknown, ...]``, which pyright strict reports. A named
# tuple is not one: its class would be lost.
def _is_tuple(value: object) -> TypeIs[tuple[object, ...]]:
    return type(value) is tuple
