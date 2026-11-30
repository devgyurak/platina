"""The run-time "value is a ``T``" check, one implementation (design 8.2, maintainer 2026-12-01).

The comparison operators, every value of ``in_``, ``.to(value)`` and ``.add(delta)`` use it, for
a caller the type checkers did not stop. A declared type is read as the checkers read it
(``Annotated`` stripped, a PEP 695 ``type`` alias resolved, unions flattened) and mapped to the
class a value is checked against: ``Id[E]`` to ``uuid.UUID`` (a key is stored as a plain
``UUID``; ``Id[E]`` brands it at the type level only, #9 decision D3), a ``NewType`` to its
supertype. A ``bool`` is not a number (``True`` against an ``integer`` is 42883 in PostgreSQL),
an ``int`` is a ``float`` (the typing spec's promotion), and a ``date`` column takes exactly a
``date`` (a ``datetime`` never equals one and is truncated when stored). A type that Phase 1a has
no column type for (``Literal``, a generic alias, ``object``, ``Any``, a union other than
``X | None``) has no class: the caller raises. The final list of column types belongs to the type
mapping (#9's registry part), which is expected to take this mapping over (ADR-0012 puts the type
mapping in ``schema``).
"""

import annotationlib
import types
import typing
import uuid
from datetime import date, datetime
from decimal import Decimal

from platina.core.schema.types import Id

_NUMBERS = (int, float, Decimal)


def members(tp: object) -> tuple[object, ...]:
    """The members of ``tp`` as the type checkers see it: ``Annotated[...]`` stripped, a PEP 695
    ``type`` alias replaced by its value (``FORWARDREF``) and unions flattened; one member for a
    type that is not a union."""
    if typing.get_origin(tp) is typing.Annotated:
        return members(typing.get_args(tp)[0])
    if isinstance(tp, typing.TypeAliasType):
        value = annotationlib.call_evaluate_function(
            tp.evaluate_value, annotationlib.Format.FORWARDREF
        )
        return members(value)
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        return tuple(member for arg in typing.get_args(tp) for member in members(arg))
    return (tp,)


def without_none(tp: object) -> tuple[object, bool]:
    """``(T, nullable)``: the one member of ``tp`` that is not ``None`` (``tp`` itself when there
    are several), and whether ``None`` is a member."""
    found = members(tp)
    rest = tuple(member for member in found if member is not types.NoneType)
    return (rest[0] if len(rest) == 1 else tp), len(rest) < len(found)


def runtime_class(declared: object) -> type | None:
    """The class a value of the declared type is checked against, or ``None`` when Phase 1a has
    no column type for it."""
    base, _ = without_none(declared)
    while isinstance(base, typing.NewType):
        found = members(base.__supertype__)
        if len(found) != 1:  # a NewType over a union: no column type
            return None
        (base,) = found
    if base is Id or typing.get_origin(base) is Id:
        return uuid.UUID
    if not isinstance(base, type) or base is object or base is typing.Any:
        return None
    return base


def accepts(cls: type, value: object, /) -> bool:
    """Whether ``value`` is a value of a column whose run-time class is ``cls`` (design 8.2)."""
    if isinstance(value, bool) and cls in _NUMBERS:
        return False
    if cls is float:
        return isinstance(value, (int, float))
    if cls is date:
        return isinstance(value, date) and not isinstance(value, datetime)
    return isinstance(value, cls)


def mismatch_hint(cls: type, value: object, /) -> str:
    """What to pass instead, by cause."""
    if isinstance(value, bool) and cls in _NUMBERS:
        return "a bool is not a number here: pass 1 or 0"
    if cls is date and isinstance(value, datetime):
        return (
            "pass a date (`value.date()`): a datetime never equals a date column and is "
            "truncated when stored"
        )
    return f"pass a value of type {cls.__qualname__}"
