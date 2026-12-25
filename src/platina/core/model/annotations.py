"""Reading evaluated annotations, for seal's checks of classes and of use cases."""

import annotationlib
import typing
from collections.abc import Callable, Iterator
from typing import NoReturn

from platina.core.schema.mapping import without_none
from platina.core.schema.types import ENTITY_MARKER, Id, is_entity_class


def quoted_type(
    tp: object,
    alias_failed: Callable[[str, Exception], NoReturn],
    resolving: frozenset[int] = frozenset(),
) -> object | None:
    """The first quoted type left in the evaluated ``tp``: a ``str`` or a ``ForwardRef``,
    through generic arguments and ``type`` alias values; ``Literal`` arguments and ``Annotated``
    metadata are values, not types. ``alias_failed`` raises for an alias that does not evaluate."""
    if isinstance(tp, str):
        return tp
    if isinstance(tp, annotationlib.ForwardRef):
        return tp.__forward_arg__
    origin = typing.get_origin(tp)
    if origin is typing.Literal:
        return None
    if origin is typing.Annotated:
        return quoted_type(typing.get_args(tp)[0], alias_failed, resolving)
    alias = origin if isinstance(origin, typing.TypeAliasType) else tp
    if isinstance(alias, typing.TypeAliasType) and id(alias) not in resolving:
        try:
            value = alias.evaluate_value(annotationlib.Format.VALUE)
        except Exception as exc:
            alias_failed(alias.__name__, exc)
        found = quoted_type(value, alias_failed, resolving | {id(alias)})
        if found is not None:
            return found
    if isinstance(tp, typing.NewType):
        return quoted_type(tp.__supertype__, alias_failed, resolving)
    for arg in typing.get_args(tp):
        found = quoted_type(arg, alias_failed, resolving)
        if found is not None:
            return found
    return None


def is_entity(tp: object, /) -> bool:
    """An entity class: derived from ``Entity``, and not ``Entity`` itself."""
    return isinstance(tp, type) and is_entity_class(tp) and ENTITY_MARKER not in tp.__dict__


def resolved(tp: object, /) -> object:
    """``tp`` read as the type mapping reads it: through ``Annotated``, ``type`` aliases and
    ``NewType``s."""
    seen: set[int] = set()
    while id(tp) not in seen:
        seen.add(id(tp))
        if typing.get_origin(tp) is typing.Annotated:
            tp = typing.get_args(tp)[0]
        elif isinstance(tp, typing.TypeAliasType):
            tp = tp.evaluate_value(annotationlib.Format.VALUE)
        elif isinstance(tp, typing.NewType):
            tp = tp.__supertype__
        else:
            return tp
    return tp


def parts(tp: object, /, *, but_not_in: type | None = None) -> Iterator[object]:
    """``tp`` and every type inside it: through ``type`` aliases, their arguments, ``NewType``s,
    unions and collections, ``Callable`` included. An alias that names itself is read once.
    ``but_not_in``: a generic class whose arguments are left out."""
    return _parts(tp, set(), but_not_in)


def _parts(tp: object, seen: set[int], but_not_in: type | None) -> Iterator[object]:
    yield tp
    origin = typing.get_origin(tp)
    alias = origin if isinstance(origin, typing.TypeAliasType) else tp
    inside: list[object] = []
    if isinstance(alias, typing.TypeAliasType) and id(alias) not in seen:
        seen.add(id(alias))
        inside.append(alias.evaluate_value(annotationlib.Format.VALUE))
    if isinstance(tp, typing.NewType):
        inside.append(tp.__supertype__)
    arguments = typing.get_args(tp)
    if origin is typing.Annotated:
        inside.append(arguments[0])
    elif origin is not typing.Literal and (origin is None or origin is not but_not_in):
        for one in arguments:  # the parameters of a ``Callable`` are a list
            inside.extend(typing.cast("list[object]", one) if isinstance(one, list) else [one])
    for one in inside:
        yield from _parts(one, seen, but_not_in)


def id_target(declared: object, /) -> object | None:
    """``E`` of ``Id[E]`` or ``Id[E] | None``; ``None`` for any other type."""
    base = resolved(without_none(declared)[0])
    return typing.get_args(base)[0] if typing.get_origin(base) is Id else None


def metadata(tp: object, /) -> tuple[object, ...]:
    """The ``Annotated`` metadata of ``tp``, through ``type`` aliases, outermost first."""
    found: list[object] = []
    seen: set[int] = set()
    while id(tp) not in seen:
        seen.add(id(tp))
        if typing.get_origin(tp) is typing.Annotated:
            inner, *items = typing.get_args(tp)
            found.extend(items)
            tp = inner
        elif isinstance(tp, typing.TypeAliasType):
            tp = tp.evaluate_value(annotationlib.Format.VALUE)
    return tuple(found)
