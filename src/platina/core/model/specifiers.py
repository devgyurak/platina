"""Field specifiers: how a ``Col[T]`` field or a relation is declared (design section 4.2).

Each returns a ``Col`` that records the call as a :class:`FieldSpec`; the class that owns the
field decides what the record means (``@value`` accepts only ``column``). The signatures are the
ones spikes 0001, 0006 and 0007 pinned under pyright and mypy. ``T`` appears only in the return
type, because it is solved from the annotation the call is assigned to; pyright reports that
(spike 0001 L1), so each such line carries one ``reportInvalidTypeVarUse`` suppression.

The relation specifiers return a ``Rel`` / ``Owned`` holding a :class:`RelationSpec`, and are
typed by their key column (maintainer, 2026-11-30): ``owns_many`` / ``one_to_many`` take the
child's entity from the column ``target`` returns, so a target or ``order_by`` of another entity
and a non-list annotation are type errors; ``many_to_one`` takes the target from an ``Id[T]``
key. Over an ``int`` key (an ``identity``-key target) ``T`` comes from the annotation, with the L1
suppression; which entity that key points to, and whether ``via`` is a key of the declaring
class at all, are seal's checks (#9's registry part, design 8.2). A relation is never a
constructor parameter (``init: Literal[False]``).
"""

from collections.abc import Callable
from typing import Any, Literal, overload

from platina.core.expr.nodes import Node
from platina.core.model.fields import NO_DEFAULT, Col, Column, FieldSpec
from platina.core.model.relations import Owned, Rel, RelationSpec
from platina.core.schema.types import EnumAs, Generated, Id


@overload
def column[T](
    *,
    default: T,
    unique: bool = ...,
    length: int | None = ...,
    enum_as: EnumAs = ...,
) -> Col[T]: ...
@overload
def column[T](
    *,
    server_default: Node,
    init: Literal[False] = False,
    unique: bool = ...,
    length: int | None = ...,
) -> Col[T]: ...  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
@overload
def column[T](
    *,
    unique: bool = ...,
    length: int | None = ...,
    enum_as: EnumAs = ...,
) -> Col[T]: ...  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
def column(
    *,
    default: object = NO_DEFAULT,
    server_default: Node | None = None,
    init: bool = True,
    unique: bool = False,
    length: int | None = None,
    enum_as: EnumAs | None = None,
) -> Col[Any]:
    """A plain column: ``column(default=...)``, ``column(server_default=server_now())``."""
    del init  # the constructor's shape comes from the overloads; a server default is never init
    return Col(
        FieldSpec(
            "column",
            default=default,
            server_default=server_default,
            unique=unique,
            length=length,
            enum_as=enum_as,
        )
    )


def pk[T](*, generated: Generated = "uuid7", init: Literal[False] = False) -> Col[T]:  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
    """The primary key, generated: client-side UUIDv7 by default, a database identity, or
    ``"projection"`` for a read model, whose rows only a ``@projection`` adds."""
    del init
    return Col(FieldSpec("pk", generated=generated))


@overload
def fk[T](target: Callable[[], type[object]], /, *, unique: bool = ...) -> Col[T]: ...  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
@overload
def fk[T](target: Callable[[], type[object]], /, *, default: T, unique: bool = ...) -> Col[T]: ...
def fk(
    target: Callable[[], type[object]],
    /,
    *,
    default: object = NO_DEFAULT,
    unique: bool = False,
) -> Col[Any]:
    """A foreign key to the entity ``target`` returns (``fk(lambda: User)``). ``unique=True``: at
    most one row points to it (a wallet per user)."""
    return Col(FieldSpec("fk", default=default, target=target, unique=unique))


def parent_fk[T](target: Callable[[], type[object]], /, *, init: Literal[False] = False) -> Col[T]:  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
    """The key of an owned child, set by its parent's ``owns_many`` relation (#49)."""
    del init
    return Col(FieldSpec("parent_fk", target=target))


def embedded[T](*, prefix: str) -> Col[T]:  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
    """A ``@value`` stored in its own columns, named ``prefix`` + the value's field name."""
    return Col(FieldSpec("embedded", prefix=prefix))


def version_column(*, trigger: bool = False, init: Literal[False] = False) -> Col[int]:
    """The optimistic-lock version, bumped by the engine (design section 4.6). ``trigger=True``
    for a table that other programs write too: a trigger of the database then bumps it for every
    ``UPDATE`` that does not, and ``platina migrate`` creates it."""
    del init
    return Col(FieldSpec("version", trigger=trigger))


@overload
def many_to_one[T](
    *, via: Callable[[], Column[Any, Id[T]]], init: Literal[False] = False
) -> Rel[T]: ...
@overload
def many_to_one[T](
    *, via: Callable[[], Column[Any, Id[T] | None]], init: Literal[False] = False
) -> Rel[T | None]: ...
@overload
def many_to_one[T](
    *, via: Callable[[], Column[Any, int]], init: Literal[False] = False
) -> Rel[T]: ...  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
@overload
def many_to_one[T](
    *, via: Callable[[], Column[Any, int | None]], init: Literal[False] = False
) -> Rel[T | None]: ...  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
def many_to_one(*, via: Callable[[], Column[Any, Any]], init: bool = False) -> Rel[Any]:
    """The row a key column of this entity points to: ``many_to_one(via=lambda: Order.user_id)``."""
    del init
    return Rel(RelationSpec("many_to_one", via))


def one_to_many[E](
    target: Callable[[], Column[E, Any]],
    /,
    *,
    order_by: Callable[[], Column[E, Any]] | None = None,
    init: Literal[False] = False,
) -> Rel[list[E]]:
    """The rows of ``E`` whose key column ``target`` returns points to this row, read-only
    (``one_to_many(lambda: Comment.post_id)``)."""
    del init
    return Rel(RelationSpec("one_to_many", target, order_by))


def owns_many[E](
    target: Callable[[], Column[E, Any]],
    /,
    *,
    order_by: Callable[[], Column[E, Any]] | None = None,
    init: Literal[False] = False,
) -> Owned[list[E]]:
    """The owned children of an aggregate root, written through it
    (``owns_many(lambda: Item.order_id, order_by=lambda: Item.position)``, ADR-0010)."""
    del init
    return Owned(RelationSpec("owns_many", target, order_by))
