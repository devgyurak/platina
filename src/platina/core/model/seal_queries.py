"""Seal stage ⑤: the classes of query rows and the ``@query`` methods (design 4.3, 10.9).

What a method returns depends on its arguments, so its description is checked when it is called.
Seal checks what is written down: every field of a ``@dto`` class has a type a column has, and
every ``@query`` method says which rows it gives.
"""

import annotationlib
import typing
from collections.abc import Callable

from platina.core.errors import SealError
from platina.core.model.dto import is_dto, row_shape
from platina.core.model.locations import location_of
from platina.core.model.messages import type_name
from platina.core.model.queries import Query, Select, is_query_method
from platina.core.model.registry import Registry


def seal_queries(registry: Registry, /) -> None:
    """``SealError`` at the first class or method that is refused, in registry order."""
    for cls in registry.dtos:
        row_shape(cls, SealError)
    for repository in registry.repositories:
        for name, member in vars(repository).items():
            if is_query_method(member):
                _check_method(repository, name, member)


def _check_method(repository: type[object], name: str, method: Callable[..., object]) -> None:
    function: Callable[..., object] = getattr(method, "__wrapped__", method)
    annotations = annotationlib.get_annotations(function, format=annotationlib.Format.FORWARDREF)
    returned: object = annotations.get("return")
    arguments = typing.get_args(returned)
    if typing.get_origin(returned) in (Query, Select) and is_dto(arguments[0]):
        return
    says = "nothing" if returned is None else type_name(returned)
    raise SealError(
        f"{repository.__qualname__}.{name} is a @query, and its return annotation is {says}",
        location=location_of(function),
        hint="write the class of its rows: `-> Select[OrderSummary]`, or `-> Query[...]` for "
        "raw(...), where the class is a @dto class",
    )
