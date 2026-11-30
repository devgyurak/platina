"""The run-time bodies of a column's comparisons: the six operators, ``in_`` and the null tests.

``Column``'s operators are thin delegates to these (design 8.2; spike 0008 V-D6). A body takes
the column's ``ColumnRef``, never the ``Column`` object, and the one fact only ``fields`` knows -
the kind a field was declared with, which also raises when the class attribute is no longer a
declared field - as the function ``kind_of``. A right operand is a column when it is a class
access naming a ``ColumnRef`` (a relation's names a ``RelationRef``).
"""

import enum
import types
from collections.abc import Callable, Mapping
from typing import Any, TypeIs

from platina.core.expr.nodes import Compare, CompareOp, InValues, IsNull, Param
from platina.core.expr.operand import is_operand
from platina.core.expr.pred import Pred, build_pred
from platina.core.expr.refs import ColumnRef
from platina.core.model.checks import (
    accepts,
    check_value,
    declared_type,
    leaf,
    mismatch_hint,
    value_class,
    without_none,
)
from platina.core.model.class_access import ClassAccess
from platina.core.model.kinds import FieldKind
from platina.core.model.messages import field_access, field_label, usage
from platina.core.schema.types import is_entity_class, is_value_class

type KindOf = Callable[[ColumnRef], FieldKind]
"""The kind of the field a reference names (not followed into a path)."""

_SYMBOLS: Mapping[CompareOp, str] = types.MappingProxyType(
    {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
)
_ORDERING: tuple[CompareOp, ...] = ("lt", "le", "gt", "ge")


def compare(ref: ColumnRef, op: CompareOp, other: object, kind_of: KindOf) -> Pred[Any]:
    """The shared run-time body of the six operators. Checks, in order: the kind of either
    column (a field of a value or an event, a whole embedded value, enum ordering), ``None``, an
    operand that is not a column, and the value type (maintainer, 2026-12-01)."""
    operation = f"{field_label(ref)} {_SYMBOLS[op]}"
    _reject_compared_kind(ref, op, operation, kind_of)
    right_ref = _column_ref(other)
    if right_ref is not None:
        _reject_compared_kind(right_ref, op, operation, kind_of)
    if other is None:
        _, nullable = without_none(declared_type(ref, operation=operation))
        if op not in ("eq", "ne") and nullable:
            raise usage(
                ref,
                f"{operation} None is never true in SQL",
                f"test for NULL with {field_access(ref)}.is_null()",
            )
        if nullable:
            test = "is_null()" if op == "eq" else "is_not_null()"
            raise usage(
                ref,
                f"{operation} None is not a null test",
                f"write {field_access(ref)}.{test}",
            )
        raise usage(
            ref,
            f"{operation} None: {field_label(ref)} is never NULL",
            "the column is not nullable, so the comparison is never true; remove it",
        )
    if right_ref is not None:
        left_class = value_class(ref, operation)
        right_class = value_class(right_ref, operation)
        if left_class is not right_class:
            raise usage(
                ref,
                f"{operation} {field_label(right_ref)} compares {left_class.__qualname__} "
                f"with {right_class.__qualname__}",
                "columns compare only when their value types are the same (a numeric cast is "
                "#89's)",
            )
        return build_pred(Compare(op, ref, right_ref))
    if is_operand(other):
        raise usage(
            ref,
            f"{operation} takes a value or a column, not {type(other).__qualname__}",
            "compare a column with a value or another column; pass predicates to where(...)",
        )
    check_value(ref, other, operation)
    return build_pred(Compare(op, ref, Param(other)))


def null_test(ref: ColumnRef, *, negated: bool, kind_of: KindOf) -> Pred[Any]:
    """``is_null()`` / ``is_not_null()``: only on a nullable column."""
    operation = f"{field_label(ref)}.{'is_not_null' if negated else 'is_null'}()"
    _reject_compared_kind(ref, "eq", operation, kind_of)
    _, nullable = without_none(declared_type(ref, operation=operation))
    if not nullable:
        raise usage(
            ref,
            f"{operation}: {field_label(ref)} is never NULL",
            "the column is not nullable, so the test has one answer; remove it",
        )
    return build_pred(IsNull(ref, negated))


def in_values(ref: ColumnRef, values: tuple[object, ...], kind_of: KindOf) -> Pred[Any]:
    """``in_(value, *values)``; no values is a predicate that is always false."""
    operation = f"{field_label(ref)}.in_()"
    _reject_compared_kind(ref, "eq", operation, kind_of)
    for value in values:
        if value is None:
            _, nullable = without_none(declared_type(ref, operation=operation))
            raise usage(
                ref,
                f"{operation} takes no None",
                f"test for NULL with {field_access(ref)}.is_null() next to the in_()"
                if nullable
                else f"{field_label(ref)} is never NULL; remove the None",
            )
        if is_operand(value):
            raise usage(
                ref,
                f"{operation} takes values, not {type(value).__qualname__}",
                "pass plain values; compare columns with == instead",
            )
    cls = value_class(ref, operation)
    if not values:
        return build_pred(InValues(ref, ()))
    for value in values:
        if not accepts(cls, value):
            raise usage(
                ref,
                f"{operation} takes {cls.__qualname__} values, not {type(value).__qualname__}",
                mismatch_hint(cls, value),
            )
    return build_pred(InValues(ref, tuple(Param(value) for value in values)))


def _reject_compared_kind(ref: ColumnRef, op: CompareOp, operation: str, kind_of: KindOf) -> None:
    """The kind rules of a compared column: a field of a value or an event, a whole embedded
    value, and ordering on an enum (design 8.2)."""
    if not is_entity_class(ref.owner):
        owner = ref.owner.__qualname__
        # A path is the way to a field of an embedded value; an event's field has none.
        hint = (
            f"compare an entity's column; a part of an embedded value through its path "
            f"(`Order.total.path({owner}.<field>)`)"
            if is_value_class(ref.owner)
            else "compare an entity's column"
        )
        raise usage(ref, f"{operation} compares a field of {owner}, which is not an entity", hint)
    if kind_of(leaf(ref)) == "embedded":
        raise usage(
            ref,
            f"{operation} compares a whole embedded value, {field_label(ref)}",
            "compare a part through its path: `Order.total.path(Money.amount) >= Decimal(0)`",
        )
    if op in _ORDERING:
        base, _ = without_none(declared_type(ref, operation=operation))
        if isinstance(base, type) and issubclass(base, enum.Enum):
            raise usage(
                ref,
                f"{operation} orders an enum column, which Phase 1a does not",
                "compare enum members with ==, != or in_(); SQL orders a native enum by "
                "declaration and a text one by value",
            )


def _column_ref(value: object) -> ColumnRef | None:
    """The reference of ``value`` when it is a column: a class access naming a ``ColumnRef``."""
    if not _is_class_access(value):
        return None
    # ``getattr`` with a default: a relation access built without ``__init__`` is not a column
    # and goes on to the value check, as before the shared base.
    ref: object = getattr(value, "__platina_ref__", None)
    return ref if isinstance(ref, ColumnRef) else None


# Takes ``object`` on purpose: it guards callers the types did not stop (untyped code).
def _is_class_access(value: object) -> TypeIs[ClassAccess[object]]:
    return isinstance(value, ClassAccess)
