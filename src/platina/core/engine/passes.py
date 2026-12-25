"""How a pass of a consumer ended, and why a consumer stops (design 8.4; ADR-0020)."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Literal, NamedTuple

from platina.core.engine.commands import ConnectionLost, Reply, StatementFailed
from platina.core.engine.dialect import Place
from platina.core.errors import ConsumerStopped, DatabaseError, PlatinaError, SourceLocation

type PassOutcome = Literal["applied", "idle", "moved", "failed", "stopped"]
"""``applied``: the consumer went on. ``idle``: there was no event to read. ``moved``: another
worker with this consumer was faster, or another transaction wrote the same row; nothing was
written. ``failed``: the database could not be reached or could not work; the same pass may
succeed later. ``stopped``: an event cannot be applied, and no later pass changes that."""


@dataclass(frozen=True, slots=True)
class Pass:
    """How a pass ended. ``events`` were applied by it, all of the projection's type."""

    outcome: PassOutcome
    events: int = 0
    more: bool = False
    """Whether further events can be read already."""
    lag: timedelta | None = None
    """The age of the oldest committed event that the consumer has not passed; ``None`` when it is
    at the end of the log, and when the log could not be read."""
    held: timedelta | None = None
    """The age of the oldest committed event that no consumer may read yet, because a transaction
    that began before it is still open."""
    error: PlatinaError | None = None


class Consumer(NamedTuple):
    """Who stops, for the message."""

    label: str
    entity: type[object] | None
    location: SourceLocation | None


_CLASSES: Final = frozenset({"08", "40", "53", "57", "58"})
"""Connections, rollbacks, resources, an operator's intervention, the system."""
_STATES: Final = frozenset({"55P03", "25006"})
"""A lock that was not free, and a server that became a standby."""


def passes(error: DatabaseError, /) -> bool:
    """Whether the same may succeed later."""
    state = error.sqlstate or ""
    return error.connection_lost or state[:2] in _CLASSES or state in _STATES


def age_of(seconds: float | None, /) -> timedelta | None:
    return None if seconds is None else timedelta(seconds=max(0.0, seconds))


def unread(who: Consumer, reply: Reply, what: str, /) -> Pass:
    """The end of a pass whose reading did not run. ``what`` is what the consumer stops with."""
    if not isinstance(reply, (ConnectionLost, StatementFailed)):
        raise AssertionError("a pass has no deadline")
    if isinstance(reply, ConnectionLost) or passes(reply.error):
        return Pass("failed", error=reply.error)
    return Pass("stopped", error=stopped(who, reply.error, what))


def stopped(
    who: Consumer, cause: Exception, what: str, event: tuple[str, Place] | None = None, /
) -> ConsumerStopped:
    details = [("Cause", f"{type(cause).__name__}: {cause.args[0] if cause.args else cause}")]
    hint = "bring the internal schema up to date: `platina internal-schema apply`"
    if event is not None:
        name, place = event
        details.insert(0, ("Event", f"{name}, xid {place.xid}, seq {place.seq}"))
        hint = (
            "correct the projection, or the event in platina_internal.event_log, and start the "
            "worker again: it goes on at this event"
        )
    elif not (isinstance(cause, DatabaseError) and cause.sqlstate in ("42P01", "3F000")):
        hint = "correct the cause and start the worker again"
    error = ConsumerStopped(
        f"{who.label} stopped: {what}",
        entity=who.entity,
        location=who.location,
        details=tuple(details),
        hint=hint,
    )
    error.__cause__ = cause
    return error


def ahead(who: Consumer, xid: str, /) -> ConsumerStopped:
    return ConsumerStopped(
        f"{who.label} stopped: the event log is at transaction {xid}, which this server has not begun",
        entity=who.entity,
        location=who.location,
        hint="the database is a copy made with pg_dump or logical replication, and transaction "
        "IDs began again: see design 8.4 for how to go on with the event log of a copy",
    )
