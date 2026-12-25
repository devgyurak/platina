"""When a job that failed is tried again (design 4.10, ADR-0021)."""

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, ClassVar, Final

from platina.core.errors import UsageError
from platina.core.plan.options import duration


@dataclass(frozen=True, slots=True, kw_only=True)
class RetryLater:
    """At most ``max_attempts`` attempts within the time ``within`` (``"1h"``) after the first
    failure. Each wait is twice the one before, so that together they fill that time. What the
    database could not do is no attempt."""

    max_attempts: int
    within: str
    length: timedelta = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise UsageError(
                f"RetryLater(max_attempts={self.max_attempts!r}) is not an int of at least 1",
                hint="`RetryLater(max_attempts=5, within='1h')`",
            )
        object.__setattr__(self, "length", duration(self.within, "within"))

    def wait(self, attempt: int, age: timedelta, /) -> timedelta | None:
        """How long to wait after ``attempt`` failed, ``age`` after the first one did; ``None``
        when it was the last."""
        left = self.length - age
        if attempt >= self.max_attempts or left <= timedelta(0):
            return None
        waits: int = 2 ** (self.max_attempts - 1) - 1
        before: int = 2 ** (attempt - 1)
        return min(self.length * (before / waits), left)


HANDLER: Final = RetryLater(max_attempts=15, within="24h")
"""For a handler that does not say it: the first wait is about 5 s, the last half a day."""


class DomainError(Exception):
    """A base for the errors of a domain, for the one thing they can say about jobs: a job that
    raises one is not tried again, unless its class says so::

        class InsufficientBalance(DomainError, retry_later=RetryLater(max_attempts=5, within="1h")):
            ...

    ``app.run`` raises it to its caller at once, whatever the class says. A subclass inherits
    ``retry_later``. An exception that is no ``DomainError`` is one of the domain too; it only
    cannot be tried again."""

    __platina_retry__: ClassVar[RetryLater | None] = None

    def __init_subclass__(cls, *, retry_later: RetryLater | None = None, **options: Any) -> None:
        super().__init_subclass__(**options)
        if retry_later is None:
            return
        if not isinstance(retry_later, RetryLater):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise UsageError(
                f"{cls.__qualname__} has retry_later={retry_later!r}, which is not a RetryLater",
                hint="`retry_later=RetryLater(max_attempts=5, within='1h')`",
            )
        cls.__platina_retry__ = retry_later
