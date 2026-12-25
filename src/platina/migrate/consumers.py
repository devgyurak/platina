"""Where the consumers of the event log are, and moving them (design 8.4, ADR-0020)."""

import time
from dataclasses import dataclass
from datetime import timedelta
from typing import cast

from platina.core.engine.dialect import CompiledSQL
from platina.core.errors import RunTimeout, UsageError
from platina.core.plan.options import duration
from platina.migrate._session import rows_of
from platina.sql.dialects.postgresql.internal import (
    FORGET_CONSUMER,
    LAST_EVENT,
    LIST_CONSUMERS,
    SKIP_EVENTS,
)


@dataclass(frozen=True, slots=True)
class ConsumerPlace:
    """A consumer that has a place in the event log. ``waiting`` is how many events come after it,
    of any type, and ``lag`` the age of the first of them."""

    name: str
    waiting: int
    lag: timedelta | None


def consumers(dsn: str, /) -> tuple[ConsumerPlace, ...]:
    """The consumers of the database, by name. One that has never met an event is not there."""
    rows = cast(
        "tuple[tuple[str, int, float | None], ...]",
        rows_of(dsn, "platina consumers list", CompiledSQL(LIST_CONSUMERS)),
    )
    return tuple(
        ConsumerPlace(name, waiting, None if lag is None else timedelta(seconds=max(0.0, lag)))
        for name, waiting, lag in rows
    )


def forget_consumer(dsn: str, name: str, /) -> None:
    """Remove a consumer. ``expire_events`` waits for it no longer; if the app still declares it,
    it begins again at the start of the event log, so its read model has to be emptied first."""
    command = "platina consumers forget"
    if not rows_of(dsn, command, CompiledSQL(FORGET_CONSUMER, (name,))):
        raise UsageError(
            f"the database has no consumer {name!r}",
            usecase=command,
            hint="`platina consumers list` names them",
        )


def skip_events(dsn: str, name: str, /, *, timeout: str = "30s") -> None:
    """Put a consumer behind every event that is committed. For a projection whose read model has
    them already, as when an inline one becomes async. It waits for the transactions that began
    before the last of these events; ``RunTimeout`` when one is open longer than ``timeout``, and
    then the consumer is where it was."""
    command, budget = "platina consumers skip", duration(timeout)
    until = time.monotonic() + budget.total_seconds()
    last = rows_of(dsn, command, CompiledSQL(LAST_EVENT))
    skipping = CompiledSQL(SKIP_EVENTS, (name, last[0][0] if last else "0"))
    while not rows_of(dsn, command, skipping):
        if time.monotonic() >= until:
            raise RunTimeout(
                f"{name} was not moved: a transaction that began before the last event is open",
                budget=budget,
                stage="commit",
                usecase=command,
                hint="end the transactions that other connections left open, in any database of "
                "the server, or raise `timeout=`",
            )
        time.sleep(0.05)
