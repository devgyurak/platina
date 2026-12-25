"""One ``app.run``: a generator that asks for I/O and decides what its outcome means (design 4.6,
10.5; ADR-0002, ADR-0008).

It yields a command, is sent the reply and goes on; a runner never throws into it. An attempt is one
transaction: load the stages, call the use case, write and commit. What ends an attempt early is
an :class:`_Ended`, decided on after the attempt; any other exception is the caller's and leaves
through a rollback (a ``StopIteration`` as the cause of the ``RuntimeError`` that Python makes of
it in a generator). A generator that is closed (the runner was cancelled) asks for nothing more:
the runner's session ends the transaction.
"""

import re
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from itertools import count
from types import MappingProxyType
from typing import ClassVar, Final, Literal, cast

from platina.core.changes.bound import bound_usecase
from platina.core.changes.changes import StepResult, record_of
from platina.core.changes.record import Record
from platina.core.engine.arguments import packed_arguments
from platina.core.engine.commands import (
    Command,
    CommitBatch,
    ConnectionLost,
    DeadlineReached,
    FreshLsn,
    Pipeline,
    Ran,
    Reply,
    ResolveClaim,
    Result,
    Rollback,
    Sleep,
    StatementFailed,
    StoredResult,
)
from platina.core.engine.dialect import CompiledSQL, Dialect, NewJob
from platina.core.engine.fingerprint import fingerprint
from platina.core.engine.journal import Attempt, Journal, Outcome
from platina.core.engine.projections import read_model_rows
from platina.core.engine.result import (
    ConsistencyToken,
    CreatedKeys,
    RunResult,
    entity_name,
)
from platina.core.engine.stored import restored, stored
from platina.core.errors import (
    DatabaseError,
    IdempotencyKeyReuse,
    NotFound,
    OutcomeUnknown,
    RetryExhausted,
    RunTimeout,
    UsageError,
)
from platina.core.plan.declared import declarations_shown
from platina.core.plan.options import Isolation, Retry
from platina.core.plan.projections import Projections
from platina.core.plan.selects import stage_selects
from platina.core.plan.snapshots import LoadedRows, Table, named_rows, stage_values
from platina.core.plan.usecases import UsecaseRecord
from platina.core.planner.commit import InsertRows, plan_commit
from platina.core.planner.events import AppendEvents, plan_events
from platina.core.planner.upserts import UpsertRows, plan_upserts
from platina.core.schema.entities import EntityMap
from platina.core.snapshot.ids import IdSource, installed

NO_PROJECTIONS: Final[Projections] = MappingProxyType({})
NO_USECASES: Final[Mapping[str, UsecaseRecord]] = MappingProxyType({})

RESOLVE_TRIES: Final = 8
RESOLVE_WAIT: Final = Retry(base_ms=100, cap_ms=5_000)
"""How a commit of unknown outcome is asked about: long enough for a short failover, and then an
``OutcomeUnknown`` instead of a run that never ends."""

_NO_INTERNAL_TABLE: Final = frozenset({"42P01", "42703", "42501"})
"""A table or column that is not there, or that this role may not use."""

_CONFLICTS: Final = frozenset({"40001", "40P01"})
_OUT_OF_MEMORY: Final = "53200"
_SSI: Final = "predicate.c"
"""Where PostgreSQL keeps what SERIALIZABLE transactions have read. Its tables have a fixed size, and
``53200`` from there says that they are full (spike 0015). Any other ``53200`` may well come again."""


_PREFIXES: Final = {"auto": "", "job": "job:", "caller": "key:"}


@dataclass(frozen=True, slots=True)
class RunId:
    """``auto``: made for this run, known to nobody else. ``job``: the ID of a job that another
    worker may have completed. ``caller``: an idempotency key; a later run with it gets the
    stored result."""

    key: str
    kind: Literal["auto", "job", "caller"] = "auto"

    @property
    def stored(self) -> str:
        """The ID in the database. The kinds cannot meet there, and an automatic ID, a uuid7,
        sorts before the others and by its time (ADR-0009)."""
        return _PREFIXES[self.kind] + self.key


@dataclass(frozen=True, slots=True)
class RunSettings:
    """The options of a run with the app's defaults filled in."""

    isolation: Isolation
    retry: Retry
    budget: timedelta | None


@dataclass(frozen=True, slots=True)
class Sources:
    """What the core may not make itself (ADR-0002): new IDs, the time (aware, UTC) and a random
    number from 0 up to 1."""

    ids: IdSource
    clock: Callable[[], datetime]
    jitter: Callable[[], float]


def run_usecase(
    record: UsecaseRecord,
    arguments: Mapping[str, object],
    run_id: RunId,
    settings: RunSettings,
    sources: Sources,
    entities: EntityMap,
    dialect: Dialect,
    /,
    *,
    projections: Projections = NO_PROJECTIONS,
    usecases: Mapping[str, UsecaseRecord] = NO_USECASES,
    journal: Journal | None = None,
) -> Generator[Command, Reply, RunResult]:
    """Run ``record`` with the bound ``arguments`` until it commits or fails. Each attempt is
    added to ``journal`` when it ends. ``usecases`` are those of the app, by name: what ``then`` may
    name."""
    return _Run(
        record,
        arguments,
        run_id,
        settings,
        sources,
        entities,
        dialect,
        projections,
        usecases,
        [] if journal is None else journal,
    ).drive()


# --------------------------------------------------------------------------- how an attempt ends


class _Ended(Exception):
    """An attempt ended without its result."""

    outcome: ClassVar[Outcome]


class _Conflict(_Ended):
    """Rolled back; the same run may succeed from the start."""

    outcome = "conflict"

    def __init__(self, error: DatabaseError) -> None:
        super().__init__(error)
        self.error = error


class _Deadline(_Ended):
    outcome = "deadline"

    def __init__(self, error: DatabaseError | None = None) -> None:
        super().__init__(error)
        self.error = error


class _Claimed(_Ended):
    """The run ID is taken: a run with it committed."""

    outcome = "claimed"

    def __init__(self, error: DatabaseError) -> None:
        super().__init__(error)
        self.error = error


class _Unknown(_Ended):
    """The connection was lost before the result of ``COMMIT`` arrived."""

    outcome = "unknown"

    def __init__(self, error: DatabaseError, changes: Record, created: CreatedKeys | None) -> None:
        super().__init__(error)
        self.error = error
        self.changes = changes
        self.created = created


class _Run:
    def __init__(
        self,
        record: UsecaseRecord,
        arguments: Mapping[str, object],
        run_id: RunId,
        settings: RunSettings,
        sources: Sources,
        entities: EntityMap,
        dialect: Dialect,
        projections: Projections,
        usecases: Mapping[str, UsecaseRecord],
        journal: Journal,
    ) -> None:
        self._record = record
        self._arguments = arguments
        self._run_id = run_id
        self._fingerprint = fingerprint(record.name, arguments) if run_id.kind == "caller" else None
        self._settings = settings
        self._sources = sources
        self._entities = entities
        self._dialect = dialect
        self._projections = projections
        self._usecases = usecases
        self._journal = journal
        self._stage: Literal["load", "commit"] = "load"
        self._open = False
        """Whether the session may have a transaction to roll back."""
        self._result_at: int | None = None
        """Where the commit batch stores the result, for the error of a missing table."""
        self._events_at: int | None = None
        """Which statement of the commit batch appends the events."""
        self._jobs_at: int | None = None
        """Which one inserts the jobs of ``then``."""
        self._upserts: tuple[UpsertRows, ...] = ()
        self._upserts_at = 0
        """Where the statements of the projections begin in the commit batch."""
        self._refused: tuple[str, ...] = ()
        """The projections whose statement failed."""

    def drive(self) -> Generator[Command, Reply, RunResult]:
        for attempt in count(1):
            try:
                result = yield from self._attempt()
            except _Ended as end:
                ended = end
                self._note(end.outcome, end.args[0] if end.args else None)
            except GeneratorExit:  # the runner closes the engine of a run that is cancelled
                self._note("cancelled", None)
                raise
            except Exception as raised:
                self._note("failed", raised)
                yield from self._rollback()
                raise
            else:
                self._note("committed", None)
                return result
            # Outside the ``except``: what is yielded or raised here has its own cause.
            yield from self._rollback()
            match ended:
                case _Claimed(error=error):
                    if self._run_id.kind == "auto":
                        raise error
                    if (done := (yield from self._done_before(error))) is not None:
                        return done
                    self._require_attempts(attempt, error)
                case _Deadline(error=error):
                    raise self._timeout(self._stage, error) from error
                case _Unknown(error=error, changes=changes, created=created):
                    if (yield from self._committed_after_all(error)):
                        if self._run_id.kind == "auto":
                            self._found("committed")
                            token = yield from self._fresh_token(None)
                            return self._result(changes, token, created)
                        # Perhaps by another run, which waited for this one's claim.
                        if (done := (yield from self._done_before(error))) is not None:
                            self._found("claimed")
                            return done
                    self._require_attempts(attempt, error)
                case _Conflict(error=error):
                    self._require_attempts(attempt, error)
                    wait = _backoff(self._settings.retry, attempt, self._sources.jitter())
                    if isinstance((yield Sleep(wait)), DeadlineReached):
                        raise self._timeout("backoff", None) from error
                case _:
                    raise AssertionError(ended)
        raise AssertionError("attempts are not limited by the loop")

    # ------------------------------------------------------------------- an attempt

    def _note(self, outcome: Outcome, error: Exception | None) -> None:
        names = (name for statement in self._upserts for name in statement.projections)
        state = error.sqlstate if isinstance(error, DatabaseError) else None
        self._journal.append(Attempt(outcome, state, tuple(dict.fromkeys(names)), self._refused))

    def _found(self, outcome: Outcome) -> None:
        """What became of the last attempt, whose outcome was not known when it ended."""
        self._journal[-1] = replace(self._journal[-1], outcome=outcome)

    def _attempt(self) -> Generator[Command, Reply, RunResult]:
        self._stage, self._result_at, self._events_at, self._jobs_at = "load", None, None, None
        self._upserts, self._refused = (), ()
        values = yield from self._load()
        returned = self._invoke(values)
        self._stage = "commit"
        return (yield from self._commit(returned))

    def _invoke(self, values: Mapping[str, object]) -> StepResult:
        arguments = {one.name: values[one.name] for one in self._record.parameters}
        with installed(self._sources.ids), declarations_shown(self._record):
            return self._record.invoke(arguments)

    def _load(self) -> Generator[Command, Reply, dict[str, object]]:
        now = self._sources.clock()
        injected = {one.name: now for one in self._record.parameters if one.injected == "now"}
        values = {**self._arguments, **injected}
        for number, stage in enumerate(self._record.loads.stages):
            with declarations_shown(self._record):
                refs = named_rows(self._record, stage, values)
            selects = stage_selects(stage, refs, self._entities)
            first = number == 0
            tables: Sequence[Table] = ()
            if first or selects:
                head = (
                    (self._begin(), *self._budget(), self._dialect.claim(self._run_id.stored))
                    if first
                    else self._budget()
                )
                reads = [self._dialect.read(one.node) for one in selects]
                reply = yield Pipeline((*head, *reads))
                results = self._ran(reply, claim_at=len(head) - 1 if first else None)
                tables = [_rows(result) for result in results[len(head) :]]
            loaded = LoadedRows.of(selects, tables)
            values.update(stage_values(self._record, stage, refs, loaded, self._entities))
        return values

    def _commit(self, returned: StepResult) -> Generator[Command, Reply, RunResult]:
        changes = record_of(returned)
        self._refuse_strangers(changes)
        plan = plan_commit(changes, self._entities)
        making = {
            at: entity_name(statement.entity.cls)
            for at, statement in enumerate(plan.statements)
            if isinstance(statement, InsertRows) and statement.entity.identity is not None
        }
        # A stored result has the keys too, and they are made in the round trip that stores it.
        kept = (
            {at: number for number, at in enumerate(making)}
            if self._fingerprint is not None
            else {}
        )
        writes = [
            self._dialect.write(statement, keep_keys=kept.get(at))
            for at, statement in enumerate(plan.statements)
        ]
        events = self._events(changes)  # checked before a projection reads their fields
        self._upserts = plan_upserts(read_model_rows(changes.events, self._projections))
        jobs = self._jobs(changes)
        created: CreatedKeys | None = ()
        head = self._budget()
        self._upserts_at = len(head) + len(writes)
        after = self._upserts_at + len(self._upserts)
        self._events_at = after if events else None
        self._jobs_at = after + len(events) if jobs else None
        before = (
            *head,
            *writes,
            *(self._dialect.write(statement) for statement in self._upserts),
            *(self._dialect.append_events(statement) for statement in events),
            *jobs,
            *self._result_row(changes, tuple(making.values())),
            self._dialect.transaction_id(),
        )
        self._result_at = None if self._fingerprint is None else len(before) - 2
        commit_at = len(before)
        reply = yield CommitBatch((*before, self._dialect.commit(), self._dialect.position()))
        if not isinstance(reply, DeadlineReached) and making:
            created = _created(making, reply.results[len(head) :])
        if isinstance(reply, ConnectionLost) and len(reply.results) <= commit_at:
            self._open = False
            raise _Unknown(reply.error, changes, created)
        if isinstance(reply, DeadlineReached) or len(reply.results) <= commit_at:
            self._ran(reply, claim_at=None)
            raise AssertionError("a round trip that ran has a result for every statement")
        # COMMIT was answered: the transaction is over, whatever came after it.
        self._open = False
        if reply.results[commit_at].status != "COMMIT":
            raise DatabaseError(
                f"COMMIT was answered with {reply.results[commit_at].status}: nothing was written",
                sqlstate=None,
                usecase=self._record.name,
            )
        xid = _text(reply.results[commit_at - 1])
        if isinstance(reply, Ran):
            token = ConsistencyToken(xid, _text(reply.results[commit_at + 1]))
        else:
            token = yield from self._fresh_token(xid)
        return self._result(changes, token, created)

    def _events(self, changes: Record) -> tuple[AppendEvents, ...]:
        try:
            return plan_events(changes, self._entities)
        except UsageError as error:
            raise UsageError(
                f"an event cannot be stored: {error.args[0]}",
                usecase=self._record.name,
                entity=error.entity,
                field=error.field,
                location=self._record.location,
                hint=error.hint,
            ) from None

    def _jobs(self, changes: Record) -> tuple[CompiledSQL, ...]:
        """The statement for the use cases of ``then``; none without one."""
        jobs: list[NewJob] = []
        for bound in changes.after:
            name = bound_usecase(bound)
            record = self._usecases.get(name)
            if record is None:
                raise UsageError(
                    f"then(...) names {name}, which is not a use case of this app",
                    usecase=self._record.name,
                    location=self._record.location,
                    hint="list its module, or a package above it, in `App(modules=[...])`",
                )
            jobs.append(NewJob(name, packed_arguments(bound, record, self._record.name)))
        return (self._dialect.add_jobs(jobs),) if jobs else ()

    def _result(
        self, changes: Record, token: ConsistencyToken, created: CreatedKeys | None
    ) -> RunResult:
        value = None if changes.value is None else changes.value.value
        return RunResult(self._run_id.key, token, changes.events, value=value, created_keys=created)

    def _result_row(self, changes: Record, making: Sequence[str]) -> tuple[CompiledSQL, ...]:
        """For a caller's key only."""
        if self._fingerprint is None:
            return ()
        value = None if changes.value is None else changes.value.value
        result = stored(value, self._record.name)
        return (self._dialect.store_result(self._run_id.stored, self._fingerprint, result, making),)

    def _refuse_strangers(self, changes: Record) -> None:
        """A class outside the app's modules has no checked table (ADR-0014)."""
        known = {info.cls for info in self._entities.entities} | {
            info.cls for info in self._entities.events
        }
        written = [("entity", type(write.row)) for write in changes.writes]
        emitted = [("event", type(event)) for event in changes.events]
        for kind, entity in (*written, *emitted):
            if entity not in known:
                raise UsageError(
                    f"{entity.__qualname__} is not an {kind} of this app",
                    usecase=self._record.name,
                    entity=entity,
                    location=self._record.location,
                    hint=f"list its module, {entity.__module__}, in `App(modules=[...])`",
                )

    def _ran(self, reply: Reply, *, claim_at: int | None) -> tuple[Result, ...]:
        """The results of a round trip before ``COMMIT``, or how the attempt ends."""
        match reply:
            case Ran(results):
                self._open = True
                return results
            case DeadlineReached(error=error):
                raise _Deadline(error)
            case ConnectionLost(error=error):
                # Before COMMIT is sent nothing can have been written.
                self._open = False
                raise error
            case StatementFailed(error=error):
                self._open = True
                state = error.sqlstate
                if self._events_at is not None and self._stage == "commit":
                    at = reply.at - self._upserts_at
                    self._refused = (
                        self._upserts[at].projections if at in range(len(self._upserts)) else ()
                    )
                if state == "23505" and reply.at == claim_at:
                    raise _Claimed(error)
                if state in _CONFLICTS or (state == "23505" and self._settings.retry.on_unique):
                    raise _Conflict(error)
                if state == _OUT_OF_MEMORY and reply.source_file == _SSI:
                    raise _Conflict(error)
                if state == "57014" and reply.deadline_passed and self._settings.budget:
                    raise _Deadline(error)
                if state == "23502" and reply.at == self._events_at:
                    raise NotFound(
                        "an event belongs to an aggregate that has no row",
                        usecase=self._record.name,
                        location=self._record.location,
                        hint="emit an event for a row that the use case loads or inserts, or "
                        "declare it `@event(..., ordered=False)`",
                    ) from error
                # The statement that appends the events also writes the roots, the user's tables.
                if state in _NO_INTERNAL_TABLE and (
                    reply.at in (claim_at, self._result_at, self._jobs_at)
                    or (reply.at == self._events_at and _names_the_log(error))
                ):
                    raise _no_internal_table(error, self._record.name) from error
                raise error

    # ------------------------------------------------------------------- between attempts

    def _committed_after_all(self, lost: DatabaseError) -> Generator[Command, Reply, bool]:
        """Whether the lost commit took effect: a second claim of the ID waits for the first
        transaction to end, and fails if it committed (ADR-0008 Decision 6)."""
        error = lost
        for attempt in range(RESOLVE_TRIES):
            if attempt:
                wait = _backoff(RESOLVE_WAIT, attempt, self._sources.jitter())
                yield Sleep(wait, bounded=False)
            claim = self._dialect.claim(self._run_id.stored)
            reply = yield ResolveClaim((self._begin(), claim))
            self._open = not isinstance(reply, ConnectionLost)
            yield from self._rollback()
            match reply:
                case Ran():
                    return False
                case StatementFailed(error=DatabaseError(sqlstate="23505")) if reply.at == 1:
                    return True
                case StatementFailed() | ConnectionLost():
                    error = reply.error
                case DeadlineReached():
                    raise AssertionError("the deadline does not apply to ResolveClaim")
        raise OutcomeUnknown(
            "the connection was lost during the commit, and the database could not be asked "
            "whether it committed",
            run_id=self._run_id.key,
            usecase=self._record.name,
            hint="read the rows it writes before running it again: it took effect once or not at "
            "all",
        ) from error

    def _done_before(self, claimed: DatabaseError) -> Generator[Command, Reply, RunResult | None]:
        """The result of the run that committed under this ID. ``None`` when it was cleaned up
        after the claim failed, so that the ID is free again."""
        xid = value = created = None
        if self._fingerprint is not None:
            row = yield from self._stored_row(claimed)
            if row is None:
                return None
            found, xid, result = row
            if found != self._fingerprint:
                raise IdempotencyKeyReuse(
                    "the idempotency key belongs to an earlier run of another use case, or with "
                    "other arguments",
                    usecase=self._record.name,
                    hint="use a new key for a new request, and the same one only to repeat it",
                )
            value, created = restored(result)
        token = yield from self._fresh_token(xid)
        return RunResult(
            self._run_id.key, token, already_done=True, value=value, created_keys=created
        )

    def _stored_row(
        self, claimed: DatabaseError
    ) -> Generator[Command, Reply, tuple[object, str, str] | None]:
        """The fingerprint, the transaction ID and the JSON. A failure is tried again, and is an error of
        its own at the end: the run is known to have committed, and has to say so."""
        error = claimed
        for attempt in range(RESOLVE_TRIES):
            if attempt:
                wait = _backoff(RESOLVE_WAIT, attempt, self._sources.jitter())
                yield Sleep(wait, bounded=False)
            reply = yield StoredResult(self._dialect.stored_result(self._run_id.stored))
            match reply:
                case Ran(results):
                    rows = _rows(results[1])
                    if not rows:
                        return None
                    found, xid, result = rows[0]
                    return found, str(xid), str(result)
                case ConnectionLost(error=failed):
                    error = failed
                case StatementFailed(error=failed):
                    self._open = True
                    yield from self._rollback()
                    if failed.sqlstate in _NO_INTERNAL_TABLE:
                        raise _no_internal_table(failed, self._record.name) from failed
                    error = failed
                case DeadlineReached():
                    raise AssertionError("the deadline does not apply to StoredResult")
        raise DatabaseError(
            "an earlier run with this idempotency key committed, and its stored result could not "
            "be read",
            sqlstate=error.sqlstate,
            usecase=self._record.name,
            hint="call again with the same key",
        ) from error

    def _fresh_token(self, xid: str | None) -> Generator[Command, Reply, ConsistencyToken]:
        """A position not before the commit. The run is committed, so a failure here is not one
        of the run: the token says that the position is not known. Asking for a transaction ID uses
        one up, so only a run whose own is not known does."""
        later = () if xid is not None else (self._dialect.transaction_id(),)
        reply = yield FreshLsn((*later, self._dialect.position()))
        if not isinstance(reply, Ran):
            return ConsistencyToken(xid, None)
        *found, lsn = map(_text, reply.results)
        return ConsistencyToken(next(iter(found), xid), lsn)

    def _rollback(self) -> Generator[Command, Reply]:
        if self._open:
            self._open = False
            yield Rollback((self._dialect.rollback(),))

    def _require_attempts(self, attempt: int, error: DatabaseError) -> None:
        if attempt < self._settings.retry.max_attempts:
            return
        why, hint = "", "run it again later, or raise `retry=Retry(max_attempts=...)`"
        if any(one.sqlstate == _OUT_OF_MEMORY for one in self._journal):
            why = ": the server has no room left to track SERIALIZABLE transactions"
            hint = (
                "a transaction that stays open, in any database of the server, is the usual cause: "
                "look for the oldest `xact_start` in pg_stat_activity; or too many run at once. "
                "If it goes on without either, only a restart of the server ends it (design 7.3)"
            )
        elif error.sqlstate in _CONFLICTS:
            why = ": other transactions kept conflicting with it"
        raise RetryExhausted(
            f"the run did not commit in {attempt} attempt(s){why}",
            usecase=self._record.name,
            hint=hint,
        ) from error

    def _timeout(
        self, stage: Literal["load", "backoff", "commit"], error: DatabaseError | None
    ) -> RunTimeout:
        budget = self._settings.budget
        if budget is None:
            raise AssertionError("a run without a budget has no deadline")
        cut = error is None or error.sqlstate == "57014"
        return RunTimeout(
            f"the run's budget of {budget / timedelta(seconds=1):g}s ran out ({stage})",
            budget=budget,
            stage=stage,
            sqlstate="57014" if cut and error is not None else None,
            usecase=self._record.name,
            details=() if cut or error is None else (("Database", str(error.args[0])),),
            hint="nothing was committed; raise `timeout=`, or load less"
            if cut
            else "nothing was committed: the run got no connection to the database in that time",
        )

    # ------------------------------------------------------------------- statements

    def _begin(self) -> CompiledSQL:
        return self._dialect.begin(self._settings.isolation)

    def _budget(self) -> tuple[CompiledSQL, ...]:
        return () if self._settings.budget is None else (self._dialect.budget(),)


def _rows(result: Result) -> Sequence[tuple[object, ...]]:
    if isinstance(result.rows, DatabaseError):
        raise result.rows
    return result.rows


def _created(making: Mapping[int, str], results: Sequence[Result]) -> CreatedKeys | None:
    """The keys the inserts at ``making`` returned; ``None`` when one of them did not arrive."""
    created: list[tuple[str, tuple[int, ...]]] = []
    for at, name in making.items():
        if at >= len(results) or isinstance(results[at].rows, DatabaseError):
            return None
        created.append((name, tuple(cast("int", row[0]) for row in _rows(results[at]))))
    return tuple(created)


def _text(result: Result) -> str | None:
    """The one value of a position query, or ``None`` when it could not be read."""
    return None if isinstance(result.rows, DatabaseError) else str(result.rows[0][0])


def _backoff(retry: Retry, attempt: int, jitter: float) -> float:
    """Seconds to wait after ``attempt``: random up to a limit that doubles (full jitter)."""
    # The exponent is limited: the cap is reached long before a float would overflow.
    limit: int = min(retry.cap_ms, retry.base_ms * 2 ** min(attempt - 1, 32))
    return jitter * limit / 1000


def _names_the_log(error: DatabaseError) -> bool:
    """PostgreSQL names the table only in the text, with its schema or without."""
    return re.search(r"\b(platina_internal|event_log)\b", str(error.args[0])) is not None


def _no_internal_table(error: DatabaseError, usecase: str) -> DatabaseError:
    """Every run writes its ID first, so this is where a missing step shows (ADR-0009)."""
    if error.sqlstate == "42501":
        message = "this role may not use Platina's own tables"
        hint = "as their owner: `platina internal-schema apply --grant-to <this role>`"
    else:
        message = "Platina's own tables are missing from this database, or older than this release"
        hint = "`platina internal-schema apply` creates and upgrades them"
    return DatabaseError(
        f"{message}: {error.args[0]}", sqlstate=error.sqlstate, usecase=usecase, hint=hint
    )
