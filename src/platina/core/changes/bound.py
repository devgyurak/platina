"""``Bound``: a use case with its arguments, not run yet (design 4.5).

Data that ``app.run`` executes, ``then`` stores and an ``@process`` handler returns. It sits below ``plan`` and ``model``
(ADR-0012), so it names its use case by the registry name.
"""

import types
from collections.abc import Mapping, Sequence
from typing import cast

from platina.core.schema.types import is_entity_class
from platina.core.snapshot.storage import RefRow, state_of


class Bound:
    """What ``pay.bind(order=Order.ref(id))`` returns. Immutable; only ``bind`` builds one."""

    __slots__ = ("__platina_arguments__", "__platina_usecase__")

    __platina_usecase__: str
    __platina_arguments__: Mapping[str, object]

    def __init__(self, usecase: str, arguments: Mapping[str, object], /) -> None:
        object.__setattr__(self, "__platina_usecase__", usecase)
        object.__setattr__(self, "__platina_arguments__", types.MappingProxyType(dict(arguments)))

    def __setattr__(self, name: str, value: object, /) -> None:
        raise AttributeError(f"Bound is immutable; {name} was not set")

    def __eq__(self, other: object, /) -> bool:
        """Whether both run the same use case with equal arguments. Refs are equal here when they
        name the same row, so that a test can compare what a step or a handler returned."""
        if not isinstance(other, Bound):
            return NotImplemented
        if self.__platina_usecase__ != other.__platina_usecase__:
            return False
        return _equal(self.__platina_arguments__, other.__platina_arguments__)

    def __hash__(self) -> int:
        return hash((self.__platina_usecase__, *self.__platina_arguments__))

    def __repr__(self) -> str:
        """The use case and the names of its arguments: values may be personal data."""
        return f"<{self.__platina_usecase__}.bind({', '.join(self.__platina_arguments__)})>"


def _equal(left: object, right: object) -> bool:
    cls = type(left)
    if is_entity_class(cls):
        return type(right) is cls and _named(left) == _named(right)
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        ours, theirs = cast("Mapping[object, object]", left), cast("Mapping[object, object]", right)
        return ours.keys() == theirs.keys() and all(_equal(ours[key], theirs[key]) for key in ours)
    if isinstance(left, (list, tuple)) and type(right) is cls:
        pairs = cast("Sequence[object]", left), cast("Sequence[object]", right)
        return len(pairs[0]) == len(pairs[1]) and all(map(_equal, *pairs, strict=True))
    return left == right


def _named(ref: object) -> object:
    state = state_of(ref)
    return state if isinstance(state, RefRow) else id(ref)


def bound_usecase(bound: Bound, /) -> str:
    """The registry name of the use case."""
    return bound.__platina_usecase__


def bound_arguments(bound: Bound, /) -> Mapping[str, object]:
    """The arguments by parameter name, with the declared defaults; the parameters the runner
    fills are not in it."""
    return bound.__platina_arguments__
