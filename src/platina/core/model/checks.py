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

The second half resolves a column's declared type lazily and applies the check at an operator
(:func:`declared_type`, :func:`value_class`, :func:`check_value`); it takes a ``ColumnRef``, so it
never imports the ``Column`` class. #9's type-mapping part takes over the first half
(:func:`members` to :func:`mismatch_hint`, which import nothing of ``model``) and the class
lookup of :func:`value_class`.
"""

import annotationlib
import types
import typing
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from platina.core.errors import UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.messages import field_label, field_path, type_name, usage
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


# --------------------------------------------------------------------------- at an operator


def leaf(ref: ColumnRef) -> ColumnRef:
    """The field a path ends in (``Money.amount``), or ``ref`` itself."""
    return ref if ref.part is None else leaf(ref.part)


def declared_type(root: ColumnRef, /, *, operation: str) -> object:
    """The value type ``T`` of the field ``root`` names, resolved now (design 8.2, #9 decision 2).

    Only the owner's annotations are read, in ``FORWARDREF`` format, so a name that is defined
    later in the module resolves on a later call: nothing is cached. A type whose own name is
    still missing (``Col[Later | None]`` before ``Later`` exists) raises ``UsageError`` at once;
    one whose parameters are missing (``Col[Id[User]]`` before ``User``) is defined. For a path
    it is the type of the value's field (``Order.total.path(Money.amount)``: ``Decimal``).
    """
    ref = leaf(root)
    annotation = _annotations(ref.owner, annotationlib.Format.FORWARDREF)[ref.name]
    (declared,) = typing.get_args(annotation)
    if _is_defined(declared):
        return declared
    written = _annotations(ref.owner, annotationlib.Format.STRING)[ref.name]
    raise UsageError(
        f"{operation} needs the type of {field_label(ref)}, which is not defined yet",
        entity=root.owner,
        field=field_path(root),
        details=(("Annotation", written),),
        hint="define the type before this runs, or move the comparison into a lambda that seal "
        "evaluates (Check, Index, @invariant(fields=...))",
    )


def value_class(ref: ColumnRef, operation: str) -> type:
    """The run-time class of the values of ``ref``'s field; a ``UsageError`` when Phase 1a has no
    column type for its declared type (the type mapping's list, #9's registry part)."""
    declared = declared_type(ref, operation=operation)
    cls = runtime_class(declared)
    if cls is None:
        raise usage(
            ref,
            f"{operation}: Phase 1a has no column type for {type_name(declared)}",
            "declare the field with a column type (the type mapping lists them)",
        )
    return cls


def check_value(ref: ColumnRef, value: object, operation: str) -> None:
    """The one "value is a ``T``" check of comparisons, ``in_``, ``.to()`` and ``.add()``."""
    cls = value_class(ref, operation)
    if not accepts(cls, value):
        raise usage(
            ref,
            f"{operation} takes a value of type {cls.__qualname__}, not {type(value).__qualname__}",
            mismatch_hint(cls, value),
        )


def _annotations(owner: type[object], fmt: annotationlib.Format) -> dict[str, Any]:
    return annotationlib.get_annotations(owner, format=fmt)


def _is_defined(tp: object) -> bool:
    """Whether the value type's own name exists: no forward reference at its top level, in an
    ``Annotated`` base or in a member of a top-level union. A name missing deeper
    (``Id[User]``, ``list[Later]``) leaves the value type defined."""
    if typing.get_origin(tp) is typing.Annotated:
        return _is_defined(typing.get_args(tp)[0])
    if isinstance(tp, annotationlib.ForwardRef):
        return False
    if isinstance(tp, typing.TypeAliasType):  # `type MaybeLater = Later | None` before `Later`
        return _is_defined(
            annotationlib.call_evaluate_function(tp.evaluate_value, annotationlib.Format.FORWARDREF)
        )
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        return all(_is_defined(arg) for arg in typing.get_args(tp))
    return True
