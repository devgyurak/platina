"""What a run notes about its attempts, for whoever observes it (design 10.10, ADR-0018)."""

from dataclasses import dataclass
from typing import Literal

type Outcome = Literal[
    "committed", "conflict", "claimed", "deadline", "unknown", "cancelled", "failed"
]
"""``conflict``: rolled back, and may succeed from the start. ``claimed``: a run with its ID had
committed. ``unknown``: the connection was lost during the commit, and it is not known to have
taken effect. ``cancelled``: the caller stopped waiting before the commit. ``failed``: any other
error."""


@dataclass(frozen=True, slots=True)
class Attempt:
    """One try at the transaction of a run. ``projections`` are those whose rows it was to write, by registry
    name, and ``refused`` those of them whose statement failed: a conflict that only ``COMMIT``
    reports is no single statement's."""

    outcome: Outcome
    sqlstate: str | None = None
    projections: tuple[str, ...] = ()
    refused: tuple[str, ...] = ()


type Journal = list[Attempt]
