"""What the jobs of ``then`` and ``@process`` wait for, and deciding about those that were set
aside (design 4.10, 8.4, ADR-0021)."""

from dataclasses import dataclass
from datetime import timedelta
from typing import cast

from platina.core.engine.dialect import CompiledSQL
from platina.core.errors import UsageError
from platina.migrate._session import rows_of
from platina.sql.dialects.postgresql.jobs import (
    COUNT_JOBS,
    LIST_DEAD,
    RETRY_JOB,
    SKIP_JOB,
    WAKE_NEXT,
)


@dataclass(frozen=True, slots=True)
class JobCount:
    """The jobs of a handler, or of a use case that ``then`` named, that are not done."""

    handler: str
    waiting: int
    """Those that will be done, the ``blocked`` ones included."""
    dead: int
    """Those that were set aside."""
    blocked_keys: int
    """The aggregates that go no further, because one of their jobs is dead."""
    blocked: int
    """The jobs that wait behind a dead one."""
    oldest: timedelta | None
    """The age of the oldest waiting one."""


@dataclass(frozen=True, slots=True)
class DeadJob:
    """A job that was set aside. ``key`` is its aggregate; the later jobs of it wait."""

    job: int
    handler: str
    key: str | None
    error: str
    failures: int
    """Those that counted: trouble with the database does not."""
    age: timedelta


def count_jobs(dsn: str, /) -> tuple[JobCount, ...]:
    """What is not done, by handler: ``dead`` and ``blocked_keys`` are what to raise an alarm on."""
    rows = cast(
        "tuple[tuple[str, int, int, int, int, float | None], ...]",
        rows_of(dsn, "platina jobs list", CompiledSQL(COUNT_JOBS)),
    )
    return tuple(
        JobCount(*row[:5], None if row[5] is None else timedelta(seconds=max(0.0, row[5])))
        for row in rows
    )


def dead_jobs(dsn: str, /) -> tuple[DeadJob, ...]:
    """The jobs that were set aside, the oldest first."""
    rows = cast(
        "tuple[tuple[int, str, str | None, str, int, float], ...]",
        rows_of(dsn, "platina jobs dead", CompiledSQL(LIST_DEAD)),
    )
    return tuple(DeadJob(*row[:5], timedelta(seconds=max(0.0, row[5]))) for row in rows)


def retry_job(dsn: str, job: int, /, *, reason: str) -> None:
    """Try a dead job again, with all the attempts it had at first and with the same idempotency key. Who did it, when
    and why stays with the job."""
    _decide(dsn, "retry", RETRY_JOB, "retried", job, reason)


def skip_job(dsn: str, job: int, /, *, reason: str) -> None:
    """Let a dead job be, for good: the later ones of its key go on. Who did it, when and why stays
    with the job."""
    _decide(dsn, "skip", SKIP_JOB, "skipped", job, reason, CompiledSQL(WAKE_NEXT, (job,)))


def _decide(
    dsn: str, verb: str, statement: str, did: str, job: int, reason: str, *after: CompiledSQL
) -> None:
    command = f"platina jobs {verb}"
    if not reason.strip():
        raise UsageError(
            f"job {job} is not {did} without a reason",
            usecase=command,
            hint="say why: it stays with the job",
        )
    if not rows_of(dsn, command, CompiledSQL(statement, (did, reason, job)), *after):
        raise UsageError(
            f"there is no dead job {job}",
            usecase=command,
            hint="`platina jobs dead` lists them",
        )
