"""The parameters a run fills itself: the marker ``INJECTED`` and the injected types (design 4.5).

A runner-filled parameter needs a default to be omittable in ``bind`` under both checkers (PEP
612), and the default is this one marker for all of them (#48). The type says what it is filled
with; seal checks the two against each other.
"""

import enum
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Final, Literal, Never, cast

type InjectedKind = Literal["now"]


@dataclass(frozen=True, slots=True)
class InjectedType:
    """The metadata that makes an annotation an injected type."""

    kind: InjectedKind


class _Marker(enum.Enum):
    INJECTED = enum.auto()

    def __repr__(self) -> str:
        return "INJECTED"


# ``Never`` is assignable to every parameter type, and nothing can be done with it in a function.
INJECTED: Final[Never] = cast(Never, _Marker.INJECTED)
"""The default of a parameter the runner fills: ``now: Now = INJECTED``."""

type Now = Annotated[datetime, InjectedType("now")]
"""The time of the attempt, aware and in UTC; the same value everywhere in one attempt."""


def is_injected(default: object, /) -> bool:
    """Whether ``default`` is the marker."""
    return default is _Marker.INJECTED
