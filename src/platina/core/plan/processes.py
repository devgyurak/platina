"""``ProcessRecord``: an ``@process`` handler as a worker runs it (design 4.10, ADR-0021), built by
seal."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from platina.core.changes.bound import Bound
from platina.core.errors import SourceLocation, UsageError
from platina.core.plan.retrying import RetryLater


@dataclass(frozen=True, slots=True, kw_only=True)
class ProcessContext:
    """What a handler knows about its job; a test builds one."""

    idempotency_key: str
    """The same each time this event is given to this handler, and never that of another job: pass
    it to the service that is called, so that a repeated call does nothing twice."""
    attempt: int = 1
    """1 the first time, one more each time after that."""


@dataclass(frozen=True, slots=True)
class ProcessParameter:
    """A parameter after the event: the :class:`ProcessContext`, or an object of the class
    ``wants`` that ``app.provide`` knows how to make."""

    name: str
    wants: type[Any] | Literal["context"]


@dataclass(frozen=True, slots=True)
class ProcessRecord:
    """``name`` is the registry name. ``invoke`` takes the event and the parameters by name, and
    gives an awaitable of what the handler returned."""

    name: str
    location: SourceLocation | None
    events: tuple[type[object], ...]
    parameters: tuple[ProcessParameter, ...]
    timeout: timedelta
    retry: RetryLater
    invoke: Callable[..., Awaitable[object]]


def returned_by(record: ProcessRecord, returned: object, /) -> Bound | None:
    """What the handler returned, if a handler may return it."""
    if returned is None or isinstance(returned, Bound):
        return returned
    raise UsageError(
        f"{record.name} returned {type(returned).__qualname__}, not a bound use case",
        usecase=record.name,
        location=record.location,
        hint="`return confirm.bind(...)`, or None when nothing is left to do; run several use "
        "cases by ending one with `then(...)`",
    )
