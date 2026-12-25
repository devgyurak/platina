"""The run options of ``@usecase``: isolation, retry and the time budget (design 4.6, 8.3).

Plain data, below both the declarations and the engine (ADR-0012). An option that is not stated is
``None`` and takes the app's default when it runs (``TxDefaults``, #21).
"""

import enum
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Literal

from platina.core.errors import UsageError


class Isolation(enum.Enum):
    """The isolation level of a use case. READ COMMITTED is not here: each statement of a load
    would see another snapshot (design 8.3)."""

    SERIALIZABLE = "SERIALIZABLE"
    REPEATABLE_READ = "REPEATABLE READ"


type ReadLevel = Literal["statement", "snapshot", "serializable"]
"""What the queries of a read see: each its own moment, all one moment, or one that a serial order
of the commands passes through (design 4.6)."""

SERIALIZABLE: Final = Isolation.SERIALIZABLE
REPEATABLE_READ: Final = Isolation.REPEATABLE_READ


@dataclass(frozen=True, slots=True, kw_only=True)
class Retry:
    """How a run is retried after ``40001`` / ``40P01``, after a ``53200`` that says the
    server cannot track more SERIALIZABLE transactions, and after a unique violation if ``on_unique``.
    The wait before a retry is random between 0 and ``base_ms`` doubled for every
    attempt, at most ``cap_ms``."""

    max_attempts: int = 4
    on_unique: bool = False
    base_ms: int = 10
    cap_ms: int = 200

    def __post_init__(self) -> None:
        for name, least in (("max_attempts", 1), ("base_ms", 0), ("cap_ms", 0)):
            number: object = getattr(self, name)
            if type(number) is not int or number < least:
                raise UsageError(
                    f"Retry({name}={number!r}) is not an int of at least {least}",
                    hint="`Retry(max_attempts=1)` runs once, without a retry"
                    if name == "max_attempts"
                    else "give it in whole milliseconds",
                )
        if self.cap_ms < self.base_ms:
            raise UsageError(
                f"Retry(base_ms={self.base_ms}, cap_ms={self.cap_ms}) starts above its cap",
                hint="give a cap_ms of at least base_ms: no wait is longer than cap_ms",
            )
        if type(self.on_unique) is not bool:
            raise UsageError(f"Retry(on_unique={self.on_unique!r}) is not a bool")


@dataclass(frozen=True, slots=True)
class RunOptions:
    """What ``@usecase(...)`` states; ``None`` is left to the app."""

    isolation: Isolation | None = None
    retry: Retry | None = None
    timeout: timedelta | None = None


_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|s|min|h)", re.ASCII)
_UNITS = {"ms": "milliseconds", "s": "seconds", "min": "minutes", "h": "hours"}


def run_options(isolation: object, retry: object, timeout: object, /) -> RunOptions:
    """The options as given to a decorator, checked."""
    if isolation is not None and not isinstance(isolation, Isolation):
        raise UsageError(
            f"isolation={isolation!r} is not an isolation level of a use case",
            hint="SERIALIZABLE (the default) or REPEATABLE_READ; READ COMMITTED gives every "
            "statement of a load another snapshot",
        )
    if retry is not None and not isinstance(retry, Retry):
        raise UsageError(f"retry={retry!r} is not a Retry", hint="`retry=Retry(max_attempts=4)`")
    return RunOptions(isolation, retry, None if timeout is None else duration(timeout))


def duration(text: object, option: str = "timeout", /) -> timedelta:
    """``"2s"``, ``"500ms"``, ``"1.5min"`` or ``"1h"``, given for ``option``."""
    found = _DURATION.fullmatch(text) if isinstance(text, str) else None
    try:
        length = timedelta(**{_UNITS[found[2]]: float(found[1])}) if found else timedelta(0)
    except OverflowError:
        length = timedelta(0)
    if length < timedelta(milliseconds=1):
        raise UsageError(
            f"{option}={text!r} is not a duration of at least 1ms",
            hint=f'write a number and its unit, ms, s, min or h: `{option}="2s"`',
        )
    return length
