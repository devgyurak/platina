"""Observing the runs of an app (design 10.10, ADR-0018)."""

import logging
import time
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Final, Protocol

from platina.core.engine.journal import Attempt, Journal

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


@contextmanager
def observed(observers: Sequence[Observer], usecase: str, journal: Journal, /) -> Generator[None]:
    """Report the run inside the block to ``observers``."""
    began = time.monotonic()
    error: BaseException | None = None
    try:
        yield
    except BaseException as raised:
        error = raised
        raise
    finally:
        if observers:
            report = RunReport(usecase, tuple(journal), time.monotonic() - began, error)
            for observer in observers:
                try:
                    observer.run_ended(report)
                except Exception:
                    _LOG.exception("the observer %r failed on a run of %s", observer, usecase)
