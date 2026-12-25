"""Doing the jobs of ``then`` and ``@process`` (design 4.10, ADR-0021): the handler, the use case
it returned, and what is written down afterwards."""

import time
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final, NamedTuple

import anyio

from platina.app.observe import Plugin, report_job
from platina.app.services import Services
from platina.core.changes.bound import Bound
from platina.core.engine.arguments import unpacked_arguments
from platina.core.engine.commands import Command, Reply
from platina.core.engine.dialect import Dialect, Job
from platina.core.engine.jobs import (
    DONE,
    THEN,
    Ended,
    Taken,
    complete,
    hand_out,
    handler_of,
    judge,
    settle,
    take_jobs,
)
from platina.core.engine.passes import Pass
from platina.core.engine.run import RunId
from platina.core.errors import UsageError
from platina.core.plan.processes import ProcessContext, ProcessRecord, returned_by
from platina.core.plan.usecases import UsecaseRecord
from platina.core.planner.payload import event_of
from platina.core.schema.entities import EventInfo
from platina.drivers.interface import AsyncSessionSource, SessionSource
from platina.drivers.shield import shielded
from platina.runners import drive_async, drive_sync

_RUN: Final = timedelta(seconds=60)
"""What a run without a budget is given in a lease. One that needs longer is not harmed: its run ID
is claimed, and another worker that takes the job waits for it."""
_MARGIN: Final = timedelta(seconds=30)
_LAST_WORD: Final = 5
"""Seconds to give a job back, or to write how it ended, when the worker is told to end."""


class Runs(NamedTuple):
    """How ``App`` runs a bound use case under a run ID."""

    run: Callable[[Bound, RunId], Any]
    run_sync: Callable[[Bound, RunId], object]


@dataclass(frozen=True, slots=True)
class Worker:
    """Does jobs, one call for each."""

    dialect: Dialect
    usecases: Mapping[str, UsecaseRecord]
    processes: Mapping[str, ProcessRecord]
    events: Mapping[str, EventInfo]
    runs: Runs
    services: Services
    jitter: Callable[[], float]
    budget: timedelta | None
    """The app's own, for a use case that states none."""
    plugins: Sequence[Plugin]

    # ----------------------------------------------------------------- what a lane is made of

    def reading(self, handler: ProcessRecord) -> Generator[Command, Reply, Pass]:
        names = [name for name, info in self.events.items() if info.cls in handler.events]
        return hand_out(handler, names, self.dialect)

    def taking(self, handler: ProcessRecord | None, limit: int) -> Generator[Command, Reply, Taken]:
        """For a handler, or for the use cases of ``then``."""
        if handler is not None:
            names, own = [handler.name], handler.timeout
        else:
            names, own = list(self.usecases), timedelta(0)
        budgets = [one.options.timeout or self.budget or _RUN for one in self.usecases.values()]
        lease = own + max(budgets, default=_RUN) + _MARGIN
        who = THEN if handler is None else handler_of(handler)
        return take_jobs(who, names, limit, lease, self.dialect, keyed=handler is not None)

    # ----------------------------------------------------------------- one job

    async def do(self, source: AsyncSessionSource, job: Job) -> Ended:
        """Do ``job`` and write down how it ended. A worker that is told to end gives the job back, or
        writes down what it knows by then."""
        began = time.monotonic()
        try:
            ended = await self._attempt(source, job)
        except BaseException:
            await self.give_back(source, job)
            raise
        try:
            await self.write_down(source, job, ended)
        finally:
            report_job(self.plugins, job, ended, time.monotonic() - began)
        return ended

    async def write_down(self, source: AsyncSessionSource, job: Job, ended: Ended) -> None:
        """A worker that is told to end while it waits for a connection or for its next try says it
        once more, within a few seconds. An ending that is written twice is the same ending."""
        try:
            await drive_async(settle(job, ended, self.dialect), source, usecase=job.handler)
        except BaseException:
            await self._last_word(source, job, ended)
            raise

    async def give_back(self, source: AsyncSessionSource, job: Job) -> None:
        await self._last_word(source, job, None)

    async def _last_word(self, source: AsyncSessionSource, job: Job, ended: Ended | None) -> None:
        with shielded(), anyio.move_on_after(_LAST_WORD):
            await drive_async(settle(job, ended, self.dialect), source, usecase=job.handler)

    async def _attempt(self, source: AsyncSessionSource, job: Job) -> Ended:
        if job.completed:
            return DONE
        handler = None if job.event is None else self.processes[job.handler]
        try:
            bound = self._stored(job) if handler is None else await self._handled(handler, job)
        except Exception as error:
            return judge(error, job, None if handler is None else handler.retry, self.jitter())
        if bound is None:
            await drive_async(complete(job, self.dialect), source, usecase=job.handler)
            return DONE
        try:
            await self.runs.run(bound, RunId(job.id, "job"))
        except Exception as error:
            return judge(error, job, None, self.jitter())
        return DONE

    def do_sync(self, source: SessionSource, job: Job) -> Ended:
        """:meth:`do` for the job of a use case, which it does not give back."""
        began = time.monotonic()
        ended = DONE
        if not job.completed:
            try:
                self.runs.run_sync(self._stored(job), RunId(job.id, "job"))
            except Exception as error:
                ended = judge(error, job, None, self.jitter())
        drive_sync(settle(job, ended, self.dialect), source, usecase=job.handler)
        report_job(self.plugins, job, ended, time.monotonic() - began)
        return ended

    def _stored(self, job: Job) -> Bound:
        return Bound(job.handler, unpacked_arguments(job.payload, self.usecases[job.handler]))

    async def _handled(self, handler: ProcessRecord, job: Job) -> Bound | None:
        event = self._event(handler, job)
        context = ProcessContext(idempotency_key=job.id, attempt=job.attempt)
        filled = {
            one.name: context if one.wants == "context" else self.services[one.wants]
            for one in handler.parameters
        }
        with anyio.fail_after(handler.timeout.total_seconds()):
            returned = await handler.invoke(event, **filled)
        return returned_by(handler, returned)

    def _event(self, handler: ProcessRecord, job: Job) -> object:
        info = self.events.get(job.event or "")
        try:
            if info is None or info.cls not in handler.events:
                raise LookupError(f"the handler is not on {job.event}")
            return event_of(info, job.payload)
        except Exception as error:
            raise UsageError(
                f"the stored event cannot be read: {type(error).__name__}: {error}",
                usecase=handler.name,
                location=handler.location,
                hint="while a job waits, its event keeps its name and fields; a new field may "
                "be added with a default",
            ) from error
