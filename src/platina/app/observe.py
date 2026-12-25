"""Observing the runs and the consumers of an app (design 10.10, ADR-0018, ADR-0020)."""

import logging
import time
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Protocol, cast

from platina.core.engine.consume import Pass, PassOutcome
from platina.core.engine.journal import Attempt, Journal
from platina.core.errors import PlatinaError

_LOG: Final = logging.getLogger("platina")


@dataclass(frozen=True, slots=True)
class RunReport:
    """An ended ``app.run``. ``error`` is what the call raised, a cancellation included, and
    ``None`` when it returned. ``attempts`` has each time the transaction was tried, also
    without getting a connection."""

    usecase: str
    attempts: tuple[Attempt, ...]
    seconds: float
    error: BaseException | None = None


class Observer(Protocol):
    """A plugin that is told about each run: ``App(plugins=[observer])``."""

    def run_ended(self, report: RunReport, /) -> None:
        """Called once per run, after it ended (not for a call that is refused as wrong), in the thread or the event loop of the caller: it
        returns soon and does not block. What it raises is logged, and changes nothing."""
        ...


@dataclass(frozen=True, slots=True)
class ConsumerReport:
    """A consumer has looked at the event log. ``outcome`` is ``"applied"``, ``"idle"`` (nothing to
    read), ``"moved"`` (another worker was faster), ``"failed"`` (it tries again) or
    ``"stopped"`` (``error`` says why; somebody has to act)."""

    projection: str
    outcome: PassOutcome
    events: int
    """How many events were applied."""
    seconds: float
    lag: timedelta | None
    """The age of the oldest committed event that the read model does not have; ``None`` when it
    has them all, and when the database did not say."""
    held: timedelta | None
    """The age of the oldest committed event that waits for the end of an older transaction. When
    this grows, a transaction was left open."""
    error: PlatinaError | None = None


class ConsumerObserver(Protocol):
    """A plugin that is told about the consumers of ``app.work()`` and ``app.catch_up()``."""

    def consumed(self, report: ConsumerReport, /) -> None:
        """Called each time a consumer has looked at the event log, also when it found nothing.
        What it raises is logged, and changes nothing."""
        ...


type Plugin = Observer | ConsumerObserver
"""What ``App(plugins=[...])`` takes; an object may be both."""


def report_pass(plugins: Sequence[Plugin], projection: str, seconds: float, ended: Pass, /) -> None:
    """Tell the consumer observers, and the log when something is wrong."""
    if ended.outcome == "stopped":
        _LOG.error("%s", ended.error, exc_info=ended.error)
    elif ended.outcome == "failed":
        _LOG.warning("the projection %s tries again: %s", projection, ended.error)
    report = ConsumerReport(
        projection, ended.outcome, ended.events, seconds, ended.lag, ended.held, ended.error
    )
    for plugin in plugins:
        told = getattr(plugin, "consumed", None)
        if told is not None:
            try:
                told(report)
            except Exception:
                _LOG.exception("the observer %r failed on a pass of %s", plugin, projection)


@contextmanager
def observed(plugins: Sequence[Plugin], usecase: str, journal: Journal, /) -> Generator[None]:
    """Report the run inside the block to the observers in ``plugins``."""
    began = time.monotonic()
    error: BaseException | None = None
    try:
        yield
    except BaseException as raised:
        error = raised
        raise
    finally:
        observers = [one for one in plugins if hasattr(one, "run_ended")]
        if observers:
            report = RunReport(usecase, tuple(journal), time.monotonic() - began, error)
            for observer in observers:
                try:
                    cast("Observer", observer).run_ended(report)
                except Exception:
                    _LOG.exception("the observer %r failed on a run of %s", observer, usecase)
