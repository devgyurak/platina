"""Field specifiers: how a ``Col[T]`` field is declared (design section 4.2).

Each returns a ``Col`` that records the call as a :class:`FieldSpec`; the class that owns the
field decides what the record means (``@value`` accepts only ``column``). The signatures are the
ones spikes 0001, 0006 and 0007 pinned under pyright and mypy. ``T`` appears only in the return
type, because it is solved from the annotation the call is assigned to; pyright reports that
(spike 0001 L1), so each such line carries one ``reportInvalidTypeVarUse`` suppression.
"""

from collections.abc import Callable
from typing import Any, Literal, overload

from platina.core.expr.nodes import Expr
from platina.core.model.fields import NO_DEFAULT, Col, FieldSpec
from platina.core.schema.types import EnumAs, Generated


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
    server_default: Expr,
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
    server_default: Expr | None = None,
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
    """The primary key, generated: client-side UUIDv7 by default, or a database identity."""
    del init
    return Col(FieldSpec("pk", generated=generated))


@overload
def fk[T](target: Callable[[], type[object]], /) -> Col[T]: ...  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
@overload
def fk[T](target: Callable[[], type[object]], /, *, default: T) -> Col[T]: ...
def fk(target: Callable[[], type[object]], /, *, default: object = NO_DEFAULT) -> Col[Any]:
    """A foreign key to the entity ``target`` returns (``fk(lambda: User)``)."""
    return Col(FieldSpec("fk", default=default, target=target))


def parent_fk[T](target: Callable[[], type[object]], /, *, init: Literal[False] = False) -> Col[T]:  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
    """The key of an owned child, set by its parent's ``owns_many`` relation (#49)."""
    del init
    return Col(FieldSpec("parent_fk", target=target))


def embedded[T](*, prefix: str) -> Col[T]:  # pyright: ignore[reportInvalidTypeVarUse]  # T comes from the annotation (spike 0001 L1)
    """A ``@value`` stored in its own columns, named ``prefix`` + the value's field name."""
    return Col(FieldSpec("embedded", prefix=prefix))


def version_column(*, init: Literal[False] = False) -> Col[int]:
    """The optimistic-lock version, bumped by the engine (design section 4.6)."""
    del init
    return Col(FieldSpec("version"))
