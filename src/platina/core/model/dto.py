"""``@dto``: the class of a query's rows (design 4.3, 8.6).

A frozen dataclass with plain annotations: it has no table, so nothing here is a column. The types
of its fields are those of the type mapping. They are read when a query is built, so a name
defined later in the module works, and by seal.
"""

import annotationlib
from collections.abc import Callable
from dataclasses import dataclass, is_dataclass
from typing import Any, NoReturn, dataclass_transform

from platina.core.errors import PlatinaError, UsageError
from platina.core.model import declare
from platina.core.model.annotations import quoted_type
from platina.core.model.messages import type_name
from platina.core.plan.queries import RowField, RowShape
from platina.core.schema import mapping

_MARKER = "__platina_dto__"


@dataclass_transform(kw_only_default=True, frozen_default=True)
def dto[C](cls: type[C], /) -> type[C]:
    """Declare ``cls`` the class of a query's rows (``@dto class OrderSummary: number: str``)."""
    declare.reject_entity(cls, "@dto")
    if is_dataclass(cls):
        raise UsageError(
            f"@dto is applied to {cls.__qualname__}, which is a dataclass already",
            hint="decorate the class with @dto only: it makes a frozen dataclass",
        )
    made = dataclass(frozen=True, slots=True, kw_only=True)(cls)
    setattr(made, _MARKER, True)
    return made


def is_dto(tp: object, /) -> bool:
    """Whether ``tp`` was declared with ``@dto`` itself."""
    return isinstance(tp, type) and tp.__dict__.get(_MARKER) is True


def row_shape(cls: type[object], /, error: Callable[..., PlatinaError] = UsageError) -> RowShape:
    """The fields of the ``@dto`` class ``cls``, their types resolved now; ``error`` is what a
    field that no column can fill raises."""
    if not is_dto(cls):
        raise error(
            f"{type_name(cls)} is not a @dto class",
            hint="a query gives its rows as a class of yours: `@dto class OrderSummary: ...`",
        )
    annotations = _annotations(cls)
    found = tuple(_field(cls, name, declared, error) for name, declared in annotations.items())
    if not found:
        raise error(
            f"{cls.__qualname__} has no fields", hint="declare a field per column of the query"
        )
    return RowShape(cls, found)


def field_type(cls: type[object], name: str, /) -> object:
    """The type a field of the ``@dto`` class ``cls`` is declared with."""
    return _annotations(cls)[name]


def _annotations(cls: type[object]) -> dict[str, Any]:
    """Its own. A ``@dto`` class has no fields from a base: ``@dto`` refuses a class that derives
    from a dataclass."""
    return annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)


def _field(
    cls: type[object], name: str, declared: object, error: Callable[..., PlatinaError]
) -> RowField:
    def undefined(alias: str, cause: Exception) -> NoReturn:
        raise error(
            f"{cls.__qualname__}.{name}: the type {alias} cannot be evaluated: {cause}", field=name
        ) from cause

    quoted = quoted_type(declared, undefined)
    if quoted is not None:
        raise error(
            f"{cls.__qualname__}.{name} has the type {quoted!r}, which is not defined",
            field=name,
            hint="define or import it; write the annotation without quotes",
        )
    kind = mapping.column_type(declared)
    if kind is None:
        raise error(
            f"{cls.__qualname__}.{name} has the type {type_name(declared)}, which no column has",
            field=name,
            hint="a field of a @dto class holds one column: a scalar, an Id[E] or a str enum; give "
            "each part of an embedded value a field of its own",
        )
    return RowField(name, kind, mapping.without_none(declared)[1])
