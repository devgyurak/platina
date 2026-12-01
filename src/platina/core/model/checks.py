"""The run-time "value is a ``T``" check at an operator (design 8.2, maintainer 2026-12-01).

The comparison operators, every value of ``in_``, ``.to(value)`` and ``.add(delta)`` use it, for a
caller the type checkers did not stop. :func:`declared_type` resolves a column's declared type
lazily (``annotationlib`` ``FORWARDREF``, nothing cached), :func:`column_value_class` looks it up in the
type mapping (``platina.core.schema.mapping``, the one table seal reads too) and
:func:`check_value` applies the mapping's rule. It takes a ``ColumnRef``, so it never imports the
``Column`` class.
"""

import annotationlib
import types
import typing
from typing import Any

from platina.core.errors import UsageError
from platina.core.expr.refs import ColumnRef
from platina.core.model.messages import field_label, field_path, type_name, usage
from platina.core.schema import mapping
from platina.core.schema.mapping import (
    accepts,
    mismatch_hint,
    mismatch_message,
    no_column_type_hint,
)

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


def column_value_class(ref: ColumnRef, operation: str) -> type:
    """The run-time class of the values of ``ref``'s field; a ``UsageError`` when Phase 1a has no
    column type for its declared type (the type mapping's list, #9's registry part)."""
    declared = declared_type(ref, operation=operation)
    cls = mapping.value_class(declared)
    if cls is None:
        raise usage(
            ref,
            f"{operation}: Phase 1a has no column type for {type_name(declared)}",
            no_column_type_hint(declared),
        )
    return cls


def check_value(ref: ColumnRef, value: object, operation: str) -> None:
    """The one "value is a ``T``" check of comparisons, ``in_``, ``.to()`` and ``.add()``."""
    cls = column_value_class(ref, operation)
    if not accepts(cls, value):
        raise usage(
            ref,
            f"{operation} {mismatch_message(cls, value)}",
            mismatch_hint(cls, value),
        )


def _annotations(owner: type[object], fmt: annotationlib.Format) -> dict[str, Any]:
    return annotationlib.get_annotations(owner, format=fmt)


def _is_defined(tp: object, resolving: frozenset[int] = frozenset()) -> bool:
    """Whether the value type's own name exists: no forward reference at its top level, in an
    ``Annotated`` base or in a member of a top-level union. A name missing deeper
    (``Id[User]``, ``list[Later]``) leaves the value type defined. An alias that refers to itself
    (``type Rec = Rec | None``) is defined; the mapping gives it no column type."""
    if typing.get_origin(tp) is typing.Annotated:
        return _is_defined(typing.get_args(tp)[0], resolving)
    if isinstance(tp, annotationlib.ForwardRef):
        return False
    if isinstance(tp, typing.TypeAliasType):  # `type MaybeLater = Later | None` before `Later`
        if id(tp) in resolving:
            return True
        return _is_defined(
            annotationlib.call_evaluate_function(
                tp.evaluate_value, annotationlib.Format.FORWARDREF
            ),
            resolving | {id(tp)},
        )
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        return all(_is_defined(arg, resolving) for arg in typing.get_args(tp))
    return True
