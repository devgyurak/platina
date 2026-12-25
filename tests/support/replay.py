"""Replaying the engine without a database (#17, design 11.4).

:func:`replay` answers each command of a run with scripted results, or with a fault at a chosen
statement, and checks the order of the transaction statements on the way: a second ``BEGIN`` in an
open transaction, or a statement outside one, is an ``AssertionError``. It computes no rows; a
test gives them, one list for each read of an attempt.
"""

import itertools
import json
import re
import types
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final, cast

from platina.core.changes.bound import Bound, bound_arguments, bound_usecase
from platina.core.engine.commands import (
    Command,
    CommitBatch,
    ConnectionLost,
    DeadlineReached,
    FreshLsn,
    Ran,
    Reply,
    Result,
    Sleep,
    StatementFailed,
    StoredResult,
)
from platina.core.engine.dialect import CompiledSQL
from platina.core.engine.journal import Attempt, Journal
from platina.core.engine.result import RunResult
from platina.core.engine.run import RunId, RunSettings, Sources, run_usecase
from platina.core.errors import DatabaseError, UniqueViolation
from platina.core.model.registry import collect
from platina.core.model.seal import seal_entities
from platina.core.model.seal_projections import seal_projections
from platina.core.model.seal_usecases import seal_usecases
from platina.core.plan.options import SERIALIZABLE, Retry
from platina.core.plan.projections import ProjectionRecord, Projections
from platina.core.plan.usecases import UsecaseRecord
from platina.core.schema.entities import EntityMap
from platina.core.snapshot.ids import active_source
from platina.sql.dialects.postgresql.compiler import PostgresCompiler
from tests.support.commits import key
from tests.support.loads import MODULE, shop

type Rows = Sequence[Sequence[tuple[object, ...]]]
"""The rows of each read of an attempt, in order."""

RUN: Final = RunId("run-1")
JOB: Final = RunId("job-1", "job")
CALLER: Final = RunId("request-1", "caller")
SETTINGS: Final = RunSettings(SERIALIZABLE, Retry(), None)
BUDGET: Final = timedelta(seconds=2)
BUDGETED: Final = replace(SETTINGS, budget=BUDGET)
START: Final = datetime(2026, 12, 1, tzinfo=UTC)

XID: Final = "SELECT pg_current_xact_id()::text"
LSN: Final = "SELECT pg_current_wal_insert_lsn()::text"


# --------------------------------------------------------------------------- the use case


@dataclass(frozen=True)
class Prepared:
    """A sealed use case and what it is run with."""

    module: types.ModuleType
    record: UsecaseRecord
    entities: EntityMap
    arguments: Mapping[str, object]
    rows: Rows
    calls: list[Any]
    """What the use case noted: ``CALLS.append(...)``."""
    others: Mapping[str, UsecaseRecord] = field(default_factory=dict[str, UsecaseRecord])
    """The other use cases of the module, by function name."""
    projections: Projections = field(
        default_factory=dict[type[object], tuple[ProjectionRecord, ...]]
    )

    def engine(
        self,
        run_id: RunId = RUN,
        settings: RunSettings = SETTINGS,
        jitter: float = 1.0,
        journal: Journal | None = None,
    ) -> Generator[Command, Reply, RunResult]:
        ids, minutes = itertools.count(1), itertools.count()
        sources = Sources(
            ids=lambda: key(1000 + next(ids)),
            clock=lambda: START + timedelta(minutes=next(minutes)),
            jitter=lambda: jitter,
        )
        compiler = PostgresCompiler(self.entities)
        return run_usecase(
            self.record,
            self.arguments,
            run_id,
            settings,
            sources,
            self.entities,
            compiler,
            projections=self.projections,
            journal=journal,
            usecases={one.name: one for one in (self.record, *self.others.values())},
        )


def prepared(source: str, bind: str, rows: Rows = ()) -> Prepared:
    """The shop with the use case ``act`` of ``source``, bound as ``act.bind(<bind>)``. ``key(n)``
    and ``CALLS`` are there for both."""
    module = shop("", before=f"CALLS = []\n{source}".replace("def act(", "def run_act("))
    registry = collect([module])
    entities = seal_entities(registry)
    vars(module)["key"] = key
    bound: Bound = eval(f"run_act.bind({bind})", vars(module))
    name = bound_usecase(bound)
    assert name == f"{MODULE}.run_act"
    records = seal_usecases(registry, entities)
    others = {full.rpartition(".")[2]: one for full, one in records.items() if full != name}
    projections = seal_projections(registry, entities).inline
    return Prepared(
        module,
        records[name],
        entities,
        bound_arguments(bound),
        rows,
        module.CALLS,
        others,
        projections,
    )


ORDER_ROW: Final = (key(11), key(1), 7, 3, START.date(), None, 10)
WALLET_ROW: Final = (key(41), key(1), key(11))


def pay() -> Prepared:
    """Two stages, an inserted row and an updated one."""
    return prepared(
        """
def paying(order: Order) -> Wallet:
    return Wallet.ref(key(41))


@usecase
def act(
    order: Order,
    wallet: Annotated[Wallet, Load.after(paying)] = INJECTED,
    now: Now = INJECTED,
) -> Changes:
    item = Item(count=1, created_at=now, price=Money(amount=4))
    CALLS.append((item.id, now))
    return order.set(Order.count.add(1), Order.items.add(item))
""",
        "order=Order.ref(key(11))",
        [[ORDER_ROW], [WALLET_ROW]],
    )


def row_set() -> Prepared:
    """A second stage that reads the rows a function describes, with the clock; the function notes
    each of its calls."""
    return prepared(
        """
def late_items(order: Order, now: Now) -> RowSet[Item]:
    CALLS.append(now)
    return Item.where(Item.order_id == order.id, Item.created_at < now)


@usecase
def act(
    order: Order,
    late: Annotated[Sequence[Item], Load.after(late_items).load(Item.allocations)] = INJECTED,
    now: Now = INJECTED,
) -> Changes:
    return order.set(Order.count.add(len(late)))
""",
        "order=Order.ref(key(11))",
        [[ORDER_ROW], [(key(21), key(11), 1, None, START, 4)], []],
    )


def noting(note: str = "'x'") -> Prepared:
    """An event that needs no order, and nothing else."""
    return prepared(
        "from platina import emit, event\n"
        "@event(aggregate=lambda: Noted.order_id, ordered=False)\n"
        "class Noted:\n    order_id: Col[Id[Order]]\n    note: Col[str]\n"
        f"@usecase\ndef act() -> Changes:\n    return emit(Noted(order_id=key(1), note={note}))\n",
        "",
    )


EVENTFUL: Final = """
from platina import column, emit, event, projection


@event(aggregate=lambda: Counted.order_id, ordered=False)
class Counted:
    order_id: Col[Id[Order]]


class Counts(Entity, table="counts"):
    order_id: Col[Id[Order]] = pk(generated="projection")
    n: Col[int]


class Alls(Entity, table="alls"):
    name: Col[str] = pk(generated="projection")
    n: Col[int]


@projection(on=Counted, into=Counts, key=Counted.order_id)
def counts(event):
    return (Counts.n.add(1),)


@projection(on=Counted, into=Alls, key=lambda event: "all", allow_hot_key="a test")
def alls(event):
    return (Alls.n.add(1),)


@usecase
def act(order: Order) -> Changes:
    return order.set(Order.count.add(1)) + emit(Counted(order_id=order.id))
"""


MORE: Final = """
from platina import insert, version_column


class Tick(Entity, table="ticks"):
    id: Col[int] = pk(generated="identity")
    count: Col[int]


class Board(Entity, table="boards", aggregate_root=True):
    id: Col[Id[Board]] = pk()
    version: Col[int] = version_column()


@event(aggregate=lambda: Posted.board_id)
class Posted:
    board_id: Col[Id[Board]]


@usecase
def act(order: Order) -> Changes:
    counted, posted = Counted(order_id=order.id), Posted(board_id=key(5))
    return order.set(Order.count.add(1)) + insert(Tick(count=1)) + emit(counted) + emit(posted)
"""


def eventful(*, order: str = "order.id") -> Prepared:
    """An updated row, two projections and an event of ``order``."""
    source = EVENTFUL.replace("order_id=order.id", f"order_id={order}")
    return prepared(source, "order=Order.ref(key(11))", [[ORDER_ROW]])


def eventful_and_more() -> Prepared:
    """The same, with an event that has a place in the order of its aggregate, and a new row whose
    key the database makes."""
    source = EVENTFUL.partition("@usecase")[0] + MORE
    return prepared(source, "order=Order.ref(key(11))", [[ORDER_ROW]])


TICKS: Final = """
from platina import insert


class Tick(Entity, table="ticks"):
    id: Col[int] = pk(generated="identity")
    count: Col[int]


@usecase
def act(order: Order) -> Changes:
    two = insert(Tick(count=1)) + insert(Tick(count=2))
    return (order.set(Order.count.add(1)) + two).returning({"order": order.id, "ticks": 2})
"""
"""A use case that inserts two rows whose keys the database makes, and returns a value."""


def tick() -> Prepared:
    return prepared(TICKS, "order=Order.ref(key(11))", [[ORDER_ROW]])


TOCKS: Final = """
from platina import insert


class Tick(Entity, table="ticks"):
    id: Col[int] = pk(generated="identity")
    count: Col[int]


class Tock(Entity, table="tocks"):
    id: Col[int] = pk(generated="identity")
    count: Col[int]


@usecase
def act() -> Changes:
    return insert(Tock(count=1)) + insert(Tick(count=1)) + insert(Tock(count=2))
"""


def tock() -> Prepared:
    """A use case that inserts rows of two entities whose keys the database makes."""
    return prepared(TOCKS, "", [])


THEN: Final = """
from platina import then


@usecase
def note(order: Order, count: int, day: date | None = None) -> Changes:
    return Changes()


@usecase
def act(order: Order) -> Changes:
    changed = order.set(Order.count.add(1))
    for count in range(2):
        changed += then(note.bind(order=Order.ref(order.id), count=count))
    return changed
"""
"""A use case that two others follow."""


def followed() -> Prepared:
    return prepared(THEN, "order=Order.ref(key(11))", [[ORDER_ROW]])


def followed_by_a_stranger() -> Prepared:
    """The app does not have the use case that ``then`` names."""
    given = followed()
    return replace(given, others={})


def load_only(
    parameters: str, bind: str, rows: Rows, *, before: str = "", names: str = ""
) -> Prepared:
    """A use case that notes what it got and changes nothing."""
    noted = names or parameters.partition(":")[0]
    return prepared(
        f"{before}\n@usecase\ndef act({parameters}) -> Changes:\n    CALLS.append(({noted},))\n"
        "    return Changes()\n",
        bind,
        rows,
    )


# --------------------------------------------------------------------------- faults


@dataclass(frozen=True)
class Fails:
    """The statement ``at`` of the command fails. A negative number counts from the end."""

    sqlstate: str
    at: int = 0
    deadline_passed: bool = False
    source_file: str | None = None
    message: str = "scripted"


@dataclass(frozen=True)
class Lost:
    """The connection is lost at the statement ``at``; ``committed``: a ``COMMIT`` that was sent
    took effect all the same."""

    at: int = 0
    committed: bool = False


@dataclass(frozen=True)
class Late:
    """The deadline had passed before the command. ``error`` is why no connection could be had."""

    error: DatabaseError | None = None


@dataclass(frozen=True)
class Answers:
    """The statement ``at`` ran and answered ``result``."""

    at: int
    result: Result


type Fault = Fails | Lost | Late | Answers


# --------------------------------------------------------------------------- the replay


@dataclass
class Trace:
    """What a run asked for, and how it ended."""

    commands: list[Command] = field(default_factory=list[Command])
    result: RunResult | None = None
    error: Exception | None = None
    journal: Journal = field(default_factory=list[Attempt])
    committed: bool = False
    """Whether a transaction of the run took effect."""
    open: bool = False
    """Whether a transaction was left open."""

    @property
    def last_batch(self) -> list[str]:
        """The statements of the last commit batch."""
        batches = [one for one in self.commands if isinstance(one, CommitBatch)]
        return [statement.sql for statement in batches[-1].statements]

    @property
    def names(self) -> list[str]:
        return [type(command).__name__ for command in self.commands]

    @property
    def sleeps(self) -> list[float]:
        return [one.seconds for one in self.commands if isinstance(one, Sleep)]

    @property
    def unbounded(self) -> list[str]:
        """The commands no deadline applies to."""
        return [type(one).__name__ for one in self.commands if not one.bounded]

    @property
    def claimed(self) -> set[object]:
        """The run IDs the run claimed."""
        return {
            one.params[0]
            for command in self.commands
            for one in statements_of(command)
            if _is_claim(one)
        }

    def attempts(self) -> int:
        return sum(
            type(command).__name__ == "Pipeline" and _begins(command) for command in self.commands
        )

    def value(self) -> RunResult:
        assert self.error is None, self.error
        assert self.result is not None
        return self.result


def replay(
    given: Prepared,
    faults: Mapping[int, Fault] | None = None,
    *,
    run_id: RunId = RUN,
    settings: RunSettings = SETTINGS,
    jitter: float = 1.0,
    claimed: bool = False,
    stored: Sequence[tuple[object, ...]] = (),
) -> Trace:
    """Run ``given`` with a fault at the commands ``faults`` numbers. ``claimed``: a run with this
    ID committed before, and ``stored`` is its row of ``run_result``."""
    trace = Trace()
    server = _Script(given.rows, trace, taken=claimed, stored=stored)
    engine = given.engine(run_id, settings, jitter, trace.journal)
    reply: Reply | None = None
    while True:
        try:
            command = next(engine) if reply is None else engine.send(reply)
        except StopIteration as stop:
            trace.result = stop.value
            return trace
        except Exception as error:
            trace.error = error
            return trace
        assert active_source() is None, "the ID source is installed across a yield"
        assert len(trace.commands) < 100, "the run does not end"
        reply = server.answer(command, (faults or {}).get(len(trace.commands)))
        trace.commands.append(command)


class _Script:
    def __init__(
        self, rows: Rows, trace: Trace, *, taken: bool, stored: Sequence[tuple[object, ...]] = ()
    ) -> None:
        self._rows = rows
        self._trace = trace
        self._taken = taken
        self._stored = stored
        """The rows of ``run_result`` under the run's ID that are committed."""
        self._read = 0

    def answer(self, command: Command, fault: Fault | None) -> Reply:
        if isinstance(fault, Late):
            assert command.bounded, f"no deadline applies to {command}"
            return DeadlineReached(fault.error)
        statements = statements_of(command)
        at = None if fault is None else fault.at % max(1, len(statements))
        results: list[Result] = []
        for number, statement in enumerate(statements):
            if number == at and isinstance(fault, Lost):
                return self._lost(command, fault, results)
            if number == at and isinstance(fault, Fails):
                if statement.sql in ("COMMIT", "ROLLBACK"):  # over, or the session is closed
                    self._trace.open = False
                failed = error_of(fault.sqlstate, fault.message)
                return StatementFailed(
                    tuple(results), failed, fault.deadline_passed, fault.source_file
                )
            if _is_claim(statement) and (self._taken or self._trace.committed):
                return StatementFailed(tuple(results), error_of("23505"))
            if isinstance(command, StoredResult):
                results.append(self._look_up(statement))
                continue
            result = self._run(statement, inside=not isinstance(command, FreshLsn))
            answered = number == at and isinstance(fault, Answers)
            results.append(fault.result if answered and isinstance(fault, Answers) else result)
        return Ran(tuple(results))

    def _lost(self, command: Command, fault: Lost, results: list[Result]) -> ConnectionLost:
        self._trace.open = False
        if isinstance(command, CommitBatch) and fault.committed:
            self._trace.committed = True
            self._store(command)
        return ConnectionLost(tuple(results), DatabaseError("connection lost", sqlstate=None))

    def _store(self, batch: CommitBatch) -> None:
        """What a commit that took effect left in ``run_result``."""
        rows = [one.params for one in batch.statements if "run_result" in one.sql]
        self._stored = [_as_stored(row) for row in rows]

    def _look_up(self, statement: CompiledSQL) -> Result:
        """The replay's own transaction, which commits nothing of the run."""
        word = statement.sql.partition(" ")[0]
        if word == "SELECT":
            assert self._trace.open, "the result is read in a transaction"
            rows = list(self._stored)
            return Result(f"SELECT {len(rows)}", rows)
        assert (word == "BEGIN") != self._trace.open, statement.sql
        self._trace.open = word == "BEGIN"
        return Result(word)

    def _run(self, statement: CompiledSQL, *, inside: bool) -> Result:
        trace, sql = self._trace, statement.sql
        word = sql.partition(" ")[0]
        if word == "BEGIN":
            assert not trace.open, "BEGIN in an open transaction"
            trace.open = True
            self._read = 0
            return Result("BEGIN")
        if word == "ROLLBACK":
            trace.open = False
            return Result("ROLLBACK")
        if sql == LSN:
            assert not trace.open, "the position is read after COMMIT"
            return Result("SELECT 1", [("0/1A",)])
        assert trace.open or not inside, f"outside a transaction: {sql}"
        if word == "COMMIT":
            assert not trace.committed, "the run committed twice"
            trace.open, trace.committed = False, True
            return Result("COMMIT")
        if sql == XID:
            return Result("SELECT 1", [("900",)])
        if " RETURNING " in sql:
            made = [
                (501 + at,) for at, _ in enumerate(cast("Sequence[object]", statement.params[0]))
            ]
            return Result(f"INSERT 0 {len(made)}", made)
        if word in ("INSERT", "UPDATE", "DELETE") or "set_config" in sql:
            return Result(f"{word} 1")
        rows = self._rows[self._read]
        self._read += 1
        return Result(f"SELECT {len(rows)}", rows)


def error_of(sqlstate: str | None, message: str = "scripted") -> DatabaseError:
    if sqlstate == "23505":
        return UniqueViolation(message)
    return DatabaseError(message, sqlstate=sqlstate)


def statements_of(command: Command) -> tuple[CompiledSQL, ...]:
    return () if isinstance(command, Sleep) else command.statements


def _is_claim(statement: CompiledSQL) -> bool:
    return "run_claim" in statement.sql


def _begins(command: Command) -> bool:
    return any(one.sql.startswith("BEGIN") for one in statements_of(command))


# --------------------------------------------------------------------------- every point


def points(
    settings: RunSettings = SETTINGS, run_id: RunId = RUN, given: Prepared | None = None
) -> list[Any]:
    """Every statement of every command of the run that nothing disturbs."""
    commands = replay(given or pay(), settings=settings, run_id=run_id).commands
    return [(number, at) for number, one in enumerate(commands) for at in range(_size(one))]


def points_of(settings: RunSettings, run_id: RunId, *given: Prepared) -> list[Any]:
    """The points of each of ``given``, which comes first."""
    return [(one, *point) for one in given for point in points(settings, run_id, one)]


def _size(command: Command) -> int:
    return len(statements_of(command))


def assert_consistent(trace: Trace, run_id: RunId = RUN) -> None:
    """A run ends with a result if and only if it committed, leaves no transaction open and
    claims one ID."""
    assert not isinstance(trace.error, AssertionError), trace.error
    assert (trace.result is not None) == trace.committed, (trace.names, trace.error)
    assert not trace.open, trace.names
    assert trace.claimed == {run_id.stored}


def closed_at_every_command(given: Prepared) -> list[str]:
    """Close the run at each of its yields, as a cancelled runner does; what it did then."""
    total = len(replay(given).commands)
    return [_closed_at(given, number) for number in range(total)]


def _closed_at(given: Prepared, number: int) -> str:
    journal_when_closed(given, number)
    return "closed" if active_source() is None else "source left installed"


def journal_when_closed(
    given: Prepared, number: int, faults: Mapping[int, Fault] | None = None
) -> Journal:
    """What a run has noted that is closed while its command ``number`` runs."""
    trace = Trace()
    server = _Script(given.rows, trace, taken=False)
    engine = given.engine(journal=trace.journal)
    command = next(engine)
    for at in range(number):
        command = engine.send(server.answer(command, (faults or {}).get(at)))
    engine.close()  # a RuntimeError when the generator yields again
    return trace.journal


def result_of(trace: Trace) -> tuple[object, ...]:
    """The row of ``run_result`` the run wrote, as a later run reads it."""
    (row,) = [
        one.params
        for command in trace.commands
        for one in statements_of(command)
        if one.sql.startswith("INSERT INTO platina_internal.run_result")
    ]
    return _as_stored(row)


def _as_stored(row: Sequence[object]) -> tuple[object, ...]:
    """What the database makes of the values of ``store_result``: ``tick`` creates two keys."""
    _, fingerprint, result, *names = row
    created = [[name, [501, 502]] for name in names]
    return fingerprint, "900", json.dumps({**json.loads(cast("str", result)), "created": created})


def sql_of(command: Command) -> list[str]:
    return [one.sql for one in statements_of(command)]


def got(given: Prepared) -> Any:
    """The first value the use case noted; the error of the run when it failed."""
    replay(given).value()
    return given.calls[0][0]


def numbers_of(rows: Any) -> list[int]:
    """The keys of snapshots as their numbers."""
    return [row.id.int & 0xFFFF for row in rows]


def first_words(sql: str) -> str:
    """What a statement does to which table; the whole text of one without a table's columns."""
    return re.split(r" AS | \(", sql)[0]


def outcome_of(attempt: Attempt) -> str:
    return attempt.outcome
