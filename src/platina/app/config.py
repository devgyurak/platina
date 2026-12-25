"""The configuration of an ``App``: its connection pool and the defaults of its runs (design 4.1)."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from platina.core.engine.run import RunSettings
from platina.core.errors import UsageError
from platina.core.plan.options import SERIALIZABLE, Isolation, Retry, RunOptions, run_options


@dataclass(frozen=True, slots=True, kw_only=True)
class Pool:
    """How many connections the app keeps, and at most opens. ``run`` and ``run_sync`` have a pool
    each, opened by their first run."""

    min_size: int = 1
    max_size: int = 10

    def __post_init__(self) -> None:
        floor = self.min_size if type(self.min_size) is int else 0
        for name, least in (("min_size", 0), ("max_size", max(1, floor))):
            number: object = getattr(self, name)
            if type(number) is not int or number < least:
                raise UsageError(
                    f"Pool({name}={number!r}) is not an int of at least {least}",
                    hint="`Pool(min_size=2, max_size=20)`",
                )


_RETRY: Final = Retry()


@dataclass(frozen=True, slots=True, kw_only=True)
class TxDefaults:
    """What a ``@usecase`` that does not state an option runs with."""

    isolation: Isolation = SERIALIZABLE
    retry: Retry = _RETRY
    timeout: str | None = None

    def __post_init__(self) -> None:
        stated = run_options(self.isolation, self.retry, self.timeout)
        for name in ("isolation", "retry"):
            if getattr(stated, name) is None:
                raise UsageError(
                    f"TxDefaults({name}=None) leaves nothing to run with",
                    hint=f"leave `{name}=` out for Platina's own default",
                )


def settings_of(defaults: TxDefaults, stated: RunOptions, timeout: str | None, /) -> RunSettings:
    """The options of one run: ``timeout`` of the call, then the use case's, then the app's."""
    own = run_options(defaults.isolation, defaults.retry, defaults.timeout)
    call = run_options(None, None, timeout)
    return RunSettings(
        isolation=stated.isolation or defaults.isolation,
        retry=stated.retry or defaults.retry,
        budget=call.timeout or stated.timeout or own.timeout,
    )


def query_budget(defaults: TxDefaults, timeout: str | None, /) -> timedelta | None:
    """The budget of a query: ``timeout`` of the call, then the app's."""
    call = run_options(None, None, timeout)
    return call.timeout or run_options(None, None, defaults.timeout).timeout
