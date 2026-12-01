"""The run-time bodies of a column's comparisons: the six operators, ``in_``, the null tests and
``.desc()``, which follows their rules (#9 part E3).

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
from platina.core.expr.ordering import Ordering, build_ordering
from platina.core.expr.pred import Pred, build_pred
from platina.core.expr.refs import ColumnRef
from platina.core.model.checks import check_value, column_value_class, declared_type, leaf
from platina.core.model.class_access import ClassAccess
from platina.core.model.kinds import FieldKind
from platina.core.model.messages import (
    NULL_TESTS,
    compared_record_hint,
    field_access,
    field_label,
    in_none_hint,
    record_kind,
    usage,
)
from platina.core.schema import mapping
from platina.core.schema.mapping import accepts, mismatch_hint, mismatch_message, without_none
from platina.core.schema.types import is_entity_class

type KindOf = Callable[[ColumnRef], FieldKind]
"""The kind of the field a reference names (not followed into a path)."""

_SYMBOLS: Mapping[CompareOp, str] = types.MappingProxyType(
    {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
)
_ORDERING: tuple[CompareOp, ...] = ("lt", "le", "gt", "ge")


def compare(ref: ColumnRef, op: CompareOp, other: object, kind_of: KindOf) -> Pred[Any]:
    """The shared run-time body of the six operators. Checks, in order: the kind of either
    column (a field of a value or an event, a whole embedded value, enum ordering), ``None`` -
    after the column type: a column with no column type takes no operation - an operand that is
    not a column, and the value type (maintainer, 2026-12-01)."""
    operation = f"{field_label(ref)} {_SYMBOLS[op]}"
    _reject_compared_kind(ref, op, operation, kind_of)
    right_ref = _column_ref(other)
    if right_ref is not None:
        _reject_compared_kind(right_ref, op, operation, kind_of)
    if other is None:
        column_value_class(ref, operation)
        _, nullable = without_none(declared_type(ref, operation=operation))
        if op not in ("eq", "ne") and nullable:
            raise usage(
                ref,
                f"{operation} None is never true in SQL",
                f"test for NULL with {field_access(ref)}.is_null()",
            )
        if nullable:
            raise usage(
                ref,
                f"{operation} None is not a null test",
                f"write {field_access(ref)}.{NULL_TESTS[op == 'ne']}",
            )
        raise usage(
            ref,
            f"{operation} None: {field_label(ref)} is never NULL",
            "the column is not nullable, so the comparison is never true; remove it",
        )
    if right_ref is not None:
        left_class = column_value_class(ref, operation)
        right_class = column_value_class(right_ref, operation)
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
    operation = f"{field_label(ref)}.{NULL_TESTS[negated]}"
    _reject_compared_kind(ref, "eq", operation, kind_of)
    column_value_class(ref, operation)  # a column of a type with no column type has no null test
    _, nullable = without_none(declared_type(ref, operation=operation))
    if not nullable:
        raise usage(
            ref,
            f"{operation}: {field_label(ref)} is never NULL",
            "the column is not nullable, so the test has one answer; remove it",
        )
    return build_pred(IsNull(ref, negated))


def descending(ref: ColumnRef, kind_of: KindOf) -> Ordering[Any]:
    """``.desc()``: the comparisons' rules in their order - the kind of the column (a field of a
    value or an event, a whole embedded value), then its column type (maintainer, 2026-12-01).
    An enum column may be ordered here: an index orders by the stored value."""
    operation = f"{field_label(ref)}.desc()"
    _reject_compared_kind(ref, None, operation, kind_of)
    column_value_class(ref, operation)
    return build_ordering(ref, True)


def in_values(ref: ColumnRef, values: tuple[object, ...], kind_of: KindOf) -> Pred[Any]:
    """``in_(value, *values)``; no values is a predicate that is always false."""
    operation = f"{field_label(ref)}.in_()"
    _reject_compared_kind(ref, "eq", operation, kind_of)
    for value in values:
        if value is None:
            column_value_class(ref, operation)
            _, nullable = without_none(declared_type(ref, operation=operation))
            raise usage(
                ref,
                f"{operation} takes no None",
                in_none_hint(ref, nullable=nullable),
            )
        if is_operand(value):
            raise usage(
                ref,
                f"{operation} takes values, not {type(value).__qualname__}",
                "pass plain values; compare columns with == instead",
            )
    cls = column_value_class(ref, operation)
    if not values:
        return build_pred(InValues(ref, ()))
    for value in values:
        if not accepts(cls, value):
            raise usage(
                ref,
                f"{operation} {mismatch_message(cls, value)}",
                mismatch_hint(cls, value),
            )
    return build_pred(InValues(ref, tuple(Param(value) for value in values)))


def _reject_compared_kind(
    ref: ColumnRef, op: CompareOp | None, operation: str, kind_of: KindOf
) -> None:
    """The kind rules of a compared column: a field of a value or an event, a whole embedded
    value, and ordering on an enum (design 8.2). ``op`` is ``None`` for ``.desc()``, which orders
    a column rather than compares it and may order an enum (an index orders stored values)."""
    verb = "orders" if op is None else "compares"
    if not is_entity_class(ref.owner):
        owner = ref.owner.__qualname__
        raise usage(
            ref,
            f"{operation} {verb} a field of {owner}, which is not an entity",
            compared_record_hint(record_kind(ref.owner), owner),
        )
    if kind_of(leaf(ref)) == "embedded":
        raise usage(
            ref,
            f"{operation} {verb} a whole embedded value, {field_label(ref)}",
            "order a part through its path: `Order.total.path(Money.amount).desc()`"
            if op is None
            else "compare a part through its path: `Order.total.path(Money.amount) >= Decimal(0)`",
        )
    if op in _ORDERING:
        # Through the mapping, so a NewType over an enum is an enum here too.
        cls = mapping.value_class(declared_type(ref, operation=operation))
        if cls is not None and issubclass(cls, enum.Enum):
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
