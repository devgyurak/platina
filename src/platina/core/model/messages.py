"""How the declarations name what a message is about, and the wording that depends on a kind.

A column is named by its owner and dotted path (``Order.total.amount``) or by the class access
that reaches it (``Order.total.path(Money.amount)``); a relation by its owner and name. The
operations, comparisons and checks of the model modules word their messages with these.

A message or hint that must differ by the kind of what it is about (a value field or an event
field, the kind of a field or a relation, the declaring class, nullability) takes its text from
one table or function here, keyed by a ``kinds`` alias: the caller picks the kind, and no
conditional is spliced into an f-string. One wording test per kind pins each entry
(``tests/unit/core/model/test_wording.py``). Messages that do not vary by kind stay where they
are raised.
"""

import types
import typing
from collections.abc import Mapping
from typing import NamedTuple

from platina.core.errors import UsageError
from platina.core.expr.refs import ColumnRef, RelationRef
from platina.core.model.kinds import (
    DeclaringKind,
    DescriptorKind,
    FieldKind,
    RecordKind,
    RelationKind,
)
from platina.core.schema.types import is_value_class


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
    """A declared type for a message: a class by its qualified name, a union member by member
    (`Lvl | None`, not `__main__.Lvl | None`), anything else by its ``repr``."""
    if typing.get_origin(tp) in (typing.Union, types.UnionType):
        return " | ".join(type_name(arg) for arg in typing.get_args(tp))
    if tp is types.NoneType:
        return "None"
    if isinstance(tp, typing.NewType):  # `N1`, not `__main__.N1`
        return tp.__name__
    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if origin is typing.Literal:
        return f"Literal[{', '.join(repr(arg) for arg in args)}]"
    if origin is typing.Annotated:  # `Annotated[User, ...]`: metadata is user data, never repr'd
        return f"Annotated[{type_name(args[0])}, ...]"
    if isinstance(origin, type) and args:
        return f"{origin.__qualname__}[{', '.join(type_name(arg) for arg in args)}]"  # Id[Order]
    return tp.__qualname__ if isinstance(tp, type) else repr(tp)


def usage(ref: ColumnRef, message: str, hint: str) -> UsageError:
    """A ``UsageError`` naming the root owner and the dotted field path of ``ref``."""
    return UsageError(message, entity=ref.owner, field=field_path(ref), hint=hint)


# --------------------------------------------------------------------------- by kind


def record_kind(owner: type[object]) -> RecordKind:
    """The kind of a declaring class that is not an entity: a ``@value``, else an ``@event``."""
    return "value" if is_value_class(owner) else "event"


_COMPARED_RECORD_HINTS: Mapping[RecordKind, str] = types.MappingProxyType(
    {
        # A path is the way to a field of an embedded value; an event's field has none.
        "value": "compare an entity's column; a part of an embedded value through its path "
        "(`Order.total.path({owner}.<field>)`)",
        "event": "compare an entity's column",
    }
)


def compared_record_hint(kind: RecordKind, owner: str) -> str:
    """The hint of a comparison on a field of a value or an event (which is not an entity)."""
    return _COMPARED_RECORD_HINTS[kind].format(owner=owner)


_WRITTEN_RECORD_HINTS: Mapping[RecordKind, str] = types.MappingProxyType(
    {
        "value": "build a new {owner} with its constructor; to change an entity's embedded "
        "value, write the whole value (`Order.total.to(Money(...))`)",
        "event": "build a new {owner} with its constructor",
    }
)


def written_record_hint(kind: RecordKind, owner: str) -> str:
    """The hint of ``.to()`` / ``.add()`` on a field of a value or an event."""
    return _WRITTEN_RECORD_HINTS[kind].format(owner=owner)


class Rejection(NamedTuple):
    """A message tail and its hint."""

    message: str
    hint: str


UNASSIGNABLE: Mapping[FieldKind, Rejection] = types.MappingProxyType(
    {
        "parent_fk": Rejection(
            "is the parent key of an owned child and never changes",
            "a child never moves to another parent: remove it and add a new one under the other "
            "parent",
        ),
        "pk": Rejection(
            "is the primary key and never changes",
            "a row keeps its key; insert a new row for a new key",
        ),
        "version": Rejection(
            "is the version column, which the engine sets",
            "the engine bumps version on every write; check it with expected_version",
        ),
    }
)
"""The fields ``.to()`` never writes, by kind: ``<field> <message>`` and the hint."""

FIELD_KIND_NAMES: Mapping[FieldKind, str] = types.MappingProxyType(
    {
        "column": "a column",
        "pk": "the primary key",
        "fk": "a foreign key",
        "parent_fk": "the parent key of an owned child",
        "embedded": "a whole embedded value",
        "version": "the version column",
    }
)
"""A field kind in a sentence (``.add()``: "it is the primary key")."""

NULL_TESTS: Mapping[bool, str] = types.MappingProxyType({False: "is_null()", True: "is_not_null()"})
"""The null test, by ``negated``."""


def in_none_hint(ref: ColumnRef, *, nullable: bool) -> str:
    """The hint of a ``None`` passed to ``in_``, by the column's nullability."""
    return _IN_NONE_HINTS[nullable].format(access=field_access(ref), label=field_label(ref))


_IN_NONE_HINTS: Mapping[bool, str] = types.MappingProxyType(
    {
        True: "test for NULL with {access}.is_null() next to the in_()",
        False: "{label} is never NULL; remove the None",
    }
)

_ARTICLES: Mapping[DeclaringKind, str] = types.MappingProxyType(
    {"entity": "an", "value": "a", "event": "an"}
)


def a(kind: DeclaringKind) -> str:
    """The declaring kind with its article: ``"an entity"``, ``"a value"``, ``"an event"``."""
    return f"{_ARTICLES[kind]} {kind}"


_FIELD_ANNOTATION_HINTS: Mapping[DeclaringKind, str] = types.MappingProxyType(
    {
        "entity": "declare the field as `{name}: Col[...]`, or a relation as `Rel[...]` / "
        "`Owned[list[...]]`",
        "value": "declare the field as `{name}: Col[...]`",
        "event": "declare the field as `{name}: Col[...]`",
    }
)


def field_annotation_hint(kind: DeclaringKind, name: str) -> str:
    """The hint of an annotation that is not ``Col[...]`` (or, on an entity, a relation)."""
    return _FIELD_ANNOTATION_HINTS[kind].format(name=name)


RELATION_SPECIFIER_ON_COL_HINTS: Mapping[DeclaringKind, str] = types.MappingProxyType(
    {
        "entity": "annotate a relation `Rel[...]` (many_to_one, one_to_many) or `Owned[list[...]]` "
        "(owns_many)",
        "value": "a value has no relations; declare them on an entity",
        "event": "an event has no relations; declare them on an entity",
    }
)
"""The hint of a ``Col[...]`` field declared with a relation specifier."""


_UNANNOTATED_HINTS: Mapping[DescriptorKind, str] = types.MappingProxyType(
    {
        "relation": "annotate it: `{name}: Rel[...]` or `{name}: Owned[list[...]]` for a relation",
        "column": "annotate it: `{name}: Col[...] = column(...)`",
    }
)


def unannotated_hint(kind: DescriptorKind, name: str) -> str:
    """The hint of a field or relation declared without an annotation."""
    return _UNANNOTATED_HINTS[kind].format(name=name)


RELATION_SPECIFIERS: Mapping[bool, str] = types.MappingProxyType(
    {True: "owns_many(...)", False: "many_to_one(via=...) or one_to_many(...)"}
)
"""The specifiers that fit a relation annotation, by whether it is ``Owned``."""

RELATION_SHAPES: Mapping[RelationKind, str] = types.MappingProxyType(
    {
        "many_to_one": "Rel[E] or Rel[E | None]",
        "one_to_many": "Rel[list[E]]",
        "owns_many": "Owned[list[E]]",
    }
)
"""The exact annotation each relation specifier takes."""

EVALUABLE: Mapping[str, str] = types.MappingProxyType(
    {
        "Col": "`Col[Annotated[Later | None, 7]]` rather than `Col[Annotated[Later, 7] | None]`",
        "Rel": "`Rel[Later]` or `Rel[Later | None]`: the target entity, named plainly",
        "Owned": "`Owned[list[Later]]`: the child entity, named plainly",
    }
)
"""An annotation form Python evaluates in part, by the wrapper written (``Col`` by default)."""
