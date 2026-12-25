"""The job engine without a database, and handlers that seal refuses (#32, ADR-0021)."""

import types
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from typing import Any, Final

import anyio

from platina import Bound, JobObserver, JobReport, RetryLater
from platina.app.jobs import Worker
from platina.app.registry import SealedRegistry, seal_modules
from platina.app.services import opened
from platina.core.engine.arguments import packed_arguments, unpacked_arguments
from platina.core.engine.commands import (
    Command,
    CommitBatch,
    ConnectionLost,
    Ran,
    Reply,
    Result,
    StatementFailed,
)
from platina.core.engine.dialect import Job
from platina.core.engine.jobs import Ended, Taken
from platina.core.engine.passes import Pass
from platina.core.errors import DatabaseError, PlatinaError
from platina.core.model.registry import collect
from platina.core.model.seal_processes import seal_processes
from platina.core.plan.processes import ProcessRecord
from platina.core.plan.usecases import UsecaseRecord
from platina.drivers.interface import AsyncSession
from platina.outbox import Jobs, work_off
from platina.runners._common import lost as lose
from platina.sql.dialects.postgresql.compiler import PostgresCompiler
from tests.support.replay import statements_of
from tests.support.runners import AsyncScripted
from tests.support.runners import Script as Driven
from tests.support.seal import build_module

BANK: Final[SealedRegistry] = seal_modules(["tests.bank"])
DIALECT: Final = PostgresCompiler(BANK.entities)
PROCESSES: Final = {one.name.rpartition(".")[2]: one for one in BANK.processes}
JOB: Final = Job(7, "a-uuid", "shop.approve", "shop.Requested", "{}", 1, 0, 0.0, False)
OK: Final = Result("OK")


def usecase_record(name: str) -> UsecaseRecord:
    return BANK.usecases[f"tests.bank.usecases.{name}"]


def kept(bound: Bound, name: str) -> Bound:
    """``bound`` as a worker reads it from the job table."""
    record = usecase_record(name)
    return Bound(record.name, unpacked_arguments(packed_arguments(bound, record, "x"), record))


def waits_of(retry: RetryLater) -> list[timedelta]:
    """The waits between the attempts that ``retry`` allows, when none takes any time."""
    found = [retry.wait(at, timedelta(0)) for at in range(1, retry.max_attempts)]
    return [one for one in found if one is not None]


def nth(attempt: int, *, failures: int = 0, failing: float = 0) -> Job:
    return JOB._replace(attempt=attempt, failures=failures, failing=failing)


# --------------------------------------------------------------------------- the engine


def answered[T](engine: Generator[Command, Reply, T], *replies: Reply) -> tuple[list[Command], T]:
    """What ``engine`` asks for when it gets ``replies``, all of them, and its result."""
    commands = [next(engine)]
    for reply in replies[:-1]:
        commands.append(engine.send(reply))
    try:
        extra = engine.send(replies[-1])
    except StopIteration as stop:
        return commands, stop.value
    raise AssertionError(f"it goes on with {extra}")


def rows(*found: tuple[object, ...]) -> Ran:
    """The answer to a transaction of one statement."""
    return Ran((OK, Result("OK", found), OK))


def fails(sqlstate: str, at: int = 1) -> StatementFailed:
    return StatementFailed((OK,) * at, DatabaseError("no", sqlstate=sqlstate))


def lost() -> ConnectionLost:
    return lose((), DatabaseError("gone", sqlstate=None))


def unreachable() -> DatabaseError:
    """What a run raises that got no connection."""
    return lose((), DatabaseError("connection refused", sqlstate=None)).error


def written(commands: Sequence[Command]) -> list[str]:
    """The first words of what each commit writes."""
    batches = [one for one in commands if isinstance(one, CommitBatch)]
    return [" ".join(statements_of(one)[1].sql.split()[:2]) for one in batches]


def names(commands: Sequence[Command]) -> list[str]:
    return [type(one).__name__ for one in commands]


def lease_of(handler: str | None, *, app: timedelta | None, usecase: timedelta | None) -> timedelta:
    """How long a worker has a job, when a run gets ``app`` or, if it is given, ``usecase``."""
    stated = usecase_record("confirm")
    worker = _worker(replace(stated, options=replace(stated.options, timeout=usecase)), app)
    command = next(worker.taking(None if handler is None else PROCESSES[handler], 1))
    (lease,) = [one for one in statements_of(command)[-2].params if isinstance(one, timedelta)]
    return lease


def given_back_by_a_worker_told_to_end() -> list[str]:
    """What a driver sees that needs a moment for the connection."""
    return _written_when_told_to_end(None)


def written_down_by_a_worker_told_to_end(ended: Ended) -> list[str]:
    """The same, when the worker knows already how the job ended."""
    return _written_when_told_to_end(ended)


def written_down_as_the_worker_is_told_to_end(ended: Ended) -> list[str]:
    """Told while the statements run: they are not cut off, and not sent again."""
    return _written_when_told_to_end(ended, meanwhile=True)


def _written_when_told_to_end(ended: Ended | None, *, meanwhile: bool = False) -> list[str]:
    script = Driven()

    async def main() -> None:
        with anyio.CancelScope() as scope:
            if meanwhile:
                script.started = scope.cancel
            else:
                scope.cancel()
            worker, source = _worker(usecase_record("confirm"), None), AsyncScripted(script)
            if ended is None:
                await worker.give_back(source, JOB)
            else:
                await worker.write_down(source, JOB, ended)

    anyio.run(main)
    return [" ".join(one.sql.split()[:7]) for sent in script.sent for one in sent]


class NoConnection:
    """A pool that has none to give."""

    @asynccontextmanager
    async def session(self, max_wait: float | None = None, /) -> AsyncGenerator[AsyncSession]:
        await anyio.sleep_forever()
        raise AssertionError("it woke up")
        yield


def ends_without_a_connection(ended: Ended) -> bool:
    """Whether a worker that is told to end gives up a connection that never comes."""

    async def main() -> bool:
        with anyio.CancelScope() as scope:
            scope.cancel()
            await _worker(usecase_record("confirm"), None).write_down(NoConnection(), JOB, ended)
        return scope.cancelled_caught

    return anyio.run(main)


class Heard:
    """A plugin that keeps how the jobs ended."""

    def __init__(self) -> None:
        self.endings: list[str] = []

    def job_ended(self, report: JobReport, /) -> None:
        self.endings.append(report.ending)


def reported_by_a_worker_told_to_end() -> list[str]:
    """The job had been done before, so nothing is left but to say so."""
    heard = Heard()

    async def main() -> None:
        with anyio.CancelScope() as scope:
            scope.cancel()
            worker = _worker(usecase_record("confirm"), None, heard)
            await worker.do(AsyncScripted(Driven()), JOB._replace(completed=True))

    anyio.run(main)
    return heard.endings


def _worker(usecase: UsecaseRecord, budget: timedelta | None, *plugins: JobObserver) -> Worker:
    unused: Any = None
    return Worker(
        DIALECT, {"confirm": usecase}, PROCESSES, {}, unused, {}, unused, budget, plugins=plugins
    )


# --------------------------------------------------------------------------- the worker's loop


class Desk:
    """Jobs as a lane sees them: takes give ``batches`` in turn, and then the table is gone."""

    def __init__(self, *batches: int | Taken, seconds: float = 0) -> None:
        self.batches = list(batches)
        self.seconds = seconds
        self.asked: list[int] = []
        self.busy = self.most = self.finished = 0

    async def take(self, limit: int) -> Taken:
        self.asked.append(limit)
        if not self.batches:
            return Taken(error=DatabaseError("no table", sqlstate="42P01"), passing=False)
        batch = self.batches.pop(0)
        if isinstance(batch, Taken):
            return batch
        given = min(batch, limit)
        if batch > given:
            self.batches.insert(0, batch - given)
        return Taken((JOB,) * given)

    async def do(self, job: Job) -> None:
        self.busy += 1
        self.most = max(self.most, self.busy)
        await anyio.sleep(self.seconds)
        self.busy -= 1
        self.finished += 1

    def run(
        self, slots: int, read: Callable[[], Awaitable[Pass]] | None = None, poll: float = 0.001
    ) -> Any:
        async def main() -> PlatinaError:
            with anyio.fail_after(20):
                jobs = Jobs(read, self.take, self.do)
                return await work_off(jobs, slots, timedelta(seconds=poll))

        return anyio.run(main)


# --------------------------------------------------------------------------- declarations

_SOURCE: Final = """
from typing import Any, Protocol
from platina import *


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    version: Col[int] = version_column()


@event(aggregate=lambda: Paid.order_id)
class Paid:
    order_id: Col[Id[Order]]


@event(aggregate=lambda: Sent.order_id)
class Sent:
    order_id: Col[Id[Order]]


class Bank(Protocol): ...


@process(on={on})
async def act({parameters}):
    ...
{after}
"""


def process_module(
    parameters: str = "e: Paid", *, on: str = "Paid", after: str = ""
) -> types.ModuleType:
    source = _SOURCE.format(on=on, parameters=parameters, after=after)
    return build_module(source, name="shop.handlers")


def sealed_processes(module: types.ModuleType) -> tuple[ProcessRecord, ...]:
    return seal_processes(collect([module]))


def with_classes(record: UsecaseRecord, *without: str) -> UsecaseRecord:
    """The use case after a release that renamed the classes ``without``."""
    kept = {name: cls for name, cls in record.classes.items() if name not in without}
    return replace(record, classes=kept)


def without_parameter(record: UsecaseRecord, name: str) -> UsecaseRecord:
    """The use case after a release that took ``name`` out of its signature."""
    kept = tuple(one for one in record.parameters if one.name != name)
    return replace(record, parameters=kept)


def without_defaults(record: UsecaseRecord) -> UsecaseRecord:
    return replace(record, defaults={})


def untyped(value: Any) -> Any:
    return value


def services_during(
    factories: Any, processes: Sequence[ProcessRecord], look: Callable[[], object]
) -> tuple[dict[type[Any], object], object]:
    """The services that a worker opens, and what ``look`` says while they are open."""

    async def main() -> tuple[dict[type[Any], object], object]:
        async with opened(factories, processes) as services:
            return dict(services), look()

    return anyio.run(main)
