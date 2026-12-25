"""What a run gives its caller (design 4.5)."""

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ConsistencyToken:
    """The position of a commit, to read one's own writes: its transaction and the WAL position
    after it. A part that could not be read is ``None``; a query then goes to the primary."""

    xid: str | None
    lsn: str | None


@dataclass(frozen=True, slots=True)
class RunResult:
    """A committed run. ``already_done``: a run with this ID had committed before - an earlier
    call with the same idempotency key, another worker that completed the job, or an attempt of
    this run whose answer was lost - so this one changed nothing, and has no events."""

    run_id: str
    token: ConsistencyToken
    events: Sequence[object] = ()
    already_done: bool = False
