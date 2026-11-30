"""How the declarations name what a message is about, and the ``UsageError`` of a column.

A column is named by its owner and dotted path (``Order.total.amount``) or by the class access
that reaches it (``Order.total.path(Money.amount)``); a relation by its owner and name. The
operations, comparisons and checks of the model modules word their messages with these.
"""

from platina.core.errors import UsageError
from platina.core.expr.refs import ColumnRef, RelationRef


def field_label(ref: ColumnRef) -> str:
    """``"Order.total.amount"``: the root owner and the dotted field path."""
    return f"{ref.owner.__qualname__}.{field_path(ref)}"


def field_path(ref: ColumnRef) -> str:
    """``"total.amount"`` for ``Order.total.path(Money.amount)``, the field's name otherwise."""
    return ref.name if ref.part is None else f"{ref.name}.{field_path(ref.part)}"


def field_access(ref: ColumnRef) -> str:
    """The class access that names ``ref``: ``Order.total.path(Money.amount)`` for a path."""
    base = f"{ref.owner.__qualname__}.{ref.name}"
    return base if ref.part is None else f"{base}.path({field_access(ref.part)})"


def relation_label(ref: RelationRef) -> str:
    return f"{ref.owner.__qualname__}.{ref.name}"


def type_name(tp: object) -> str:
    return tp.__qualname__ if isinstance(tp, type) else repr(tp)


def usage(ref: ColumnRef, message: str, hint: str) -> UsageError:
    """A ``UsageError`` naming the root owner and the dotted field path of ``ref``."""
    return UsageError(message, entity=ref.owner, field=field_path(ref), hint=hint)
