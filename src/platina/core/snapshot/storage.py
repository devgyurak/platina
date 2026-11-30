"""Snapshot storage: the frozen state an entity instance holds (design 10.8, ADR-0012).

An entity keeps one slot, ``__platina_state__``, holding one of these states. Its column values
are a tuple in the entity's declaration order. A column without a value yet (an ``identity`` key
before commit, a server default, ``version``, the parent key of a constructed owned child) holds
:data:`UNSET`, which is distinct from ``None``. #11 adds the ref and chain-view states.
"""

import enum
from dataclasses import dataclass


class Unset(enum.Enum):
    """The marker of a column that has no value yet."""

    UNSET = enum.auto()

    def __repr__(self) -> str:
        return "<unset>"


UNSET = Unset.UNSET


@dataclass(frozen=True, slots=True)
class NewRow:
    """A new entity, built by its constructor and not yet committed."""

    values: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class LoadedRow:
    """A row as loaded, or as a stub builds it (ADR-0010: stubs are loaded snapshots)."""

    values: tuple[object, ...]


type RowState = NewRow | LoadedRow


def read(state: RowState, index: int, /) -> object:
    """The stored value at ``index``, :data:`UNSET` included; the caller decides what that means."""
    return state.values[index]
