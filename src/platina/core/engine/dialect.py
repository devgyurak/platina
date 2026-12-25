"""The dialect port: what the engine asks of a database's SQL (design 10.6; ADR-0012).

``platina.sql`` implements it. The engine is its only caller: the load plan and the commit planner
give data, ``Node``s and ``Statement``s, and name no dialect.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Final, NamedTuple, Protocol

from platina.core.expr.nodes import Node
from platina.core.plan.options import Isolation, ReadLevel
from platina.core.planner.commit import Statement
from platina.core.planner.events import AppendEvents
from platina.core.planner.upserts import UpsertRows
from platina.core.schema.mapping import ColumnKind


class RemainingMs(Enum):
    """The parameter a runner replaces with what is left of the budget (``commands.with_budget``)."""

    REMAINING_MS = "REMAINING_MS"
    IN_TEXT = "REMAINING_MS_IN_TEXT"
    """For a statement that takes no parameters: the number goes where its text has this value."""


@dataclass(frozen=True, slots=True)
class CompiledSQL:
    """One statement for the driver (ADR-0013): ``%s`` for a value, ``%%`` for a percent sign,
    and ``params`` in the order of the placeholders."""

    sql: str
    params: tuple[object, ...] = ()


@dataclass(frozen=True, slots=True)
class DialectCapabilities:
    """What a database can do. A difference picks a strategy, never an ``if`` on its name."""

    update_returning: bool
    data_modifying_cte: bool
    """``WITH c AS (DELETE ...) DELETE ...``: rows that point at each other go in one statement."""
    pipeline: bool
    copy: bool
    ssi: bool
    """SERIALIZABLE is optimistic: it aborts a transaction (40001) instead of making it wait."""


class Place(NamedTuple):
    """A place in the event log: the transaction of an event and its number. The order of the log
    is the order of the places."""

    xid: str
    seq: int


START: Final = Place("0", 0)
"""Before every event: where a consumer is that has no row."""


class LogRow(NamedTuple):
    """A row that :meth:`Dialect.read_log` answers with. The first five columns, which describe
    the log, are the same in every row; the others are an event, or ``None`` in the one row of a
    log without an event to apply. Ages are in seconds."""

    at: Place
    """Where the consumer is."""
    ahead: str | None
    """A transaction that this server has not begun: where the consumer is, or that of an event."""
    upto: Place
    """The last event looked at, of any type; ``at`` when there was none."""
    more: float | None
    """The age of the first event after ``upto`` that can be read already."""
    held: float | None
    """The age of the first event that cannot be read yet, because an older transaction is
    still open."""
    event: Place | None
    payload: str | None
    age: float | None


class Dialect(Protocol):
    """SQL for the entities of one app."""

    @property
    def capabilities(self) -> DialectCapabilities: ...

    def read(self, node: Node, /) -> CompiledSQL:
        """A statement that reads rows (``platina.core.expr.selects``, and ``RawSelect``)."""
        ...

    def result_kind(self, type_id: int, /) -> ColumnKind | None:
        """What a result column of the database's type ``type_id`` holds; ``None`` for a type
        that no field has."""
        ...

    def write(
        self, statement: Statement | UpsertRows, /, *, keep_keys: int | None = None
    ) -> CompiledSQL:
        """A statement of a commit plan, or of the projections. An insert of rows whose key the
        database makes returns the keys, one row each; with ``keep_keys`` it also keeps them under
        that number until the transaction ends, for ``store_result``."""
        ...

    def append_events(self, statement: AppendEvents, /) -> CompiledSQL:
        """Add rows to the event log, in their order. A row whose root has to be written first
        gets the new version from it; a not-null violation when the root has no row."""
        ...

    def begin(self, isolation: Isolation, /) -> CompiledSQL: ...

    def begin_read(self, level: ReadLevel, /) -> CompiledSQL:
        """Begin a transaction in which nothing can be written."""
        ...

    def budget(self) -> CompiledSQL:
        """Limit each later statement of the transaction to what is left of the run's budget.
        Its one parameter is ``REMAINING_MS``."""
        ...

    def budget_of_a_wait(self) -> CompiledSQL:
        """The same limit, set without a snapshot, for a transaction whose first snapshot has to
        be waited for (``begin_read("serializable")``)."""
        ...

    def claim(self, run_id: str, /) -> CompiledSQL:
        """Insert the run ID: a unique violation when a run with it committed. Never a read
        (design 8.3, the internal-table rule)."""
        ...

    def store_result(
        self, run_id: str, fingerprint: bytes, result: str, /, created: Sequence[str] = ()
    ) -> CompiledSQL:
        """Insert what a later run with the caller's key returns. ``result`` is a JSON object; the
        statement adds ``created``, a list of ``[name, keys]``: the keys kept under 0, 1, ... with
        the entity names given for them."""
        ...

    def stored_result(self, run_id: str, /) -> tuple[CompiledSQL, CompiledSQL, CompiledSQL]:
        """A READ COMMITTED transaction whose second statement reads the fingerprint, the
        transaction ID and the JSON (as text) of the stored result; no row when there is none."""
        ...

    def read_log(self, consumer: str, event: str, limit: int, /) -> tuple[CompiledSQL, ...]:
        """A READ COMMITTED transaction whose second statement looks at the next ``limit`` events
        after the consumer's place and returns those of the type ``event``, in order. It sees no
        event of a transaction that began after one that is still open (design 8.4)."""
        ...

    def log_row(self, row: tuple[object, ...], /) -> LogRow:
        """A row of :meth:`read_log`."""
        ...

    def move_consumer(self, consumer: str, before: Place, after: Place, /) -> CompiledSQL:
        """Move a consumer, or add one that is at :data:`START`. A not-null violation when it is
        not at ``before``: another worker moved it, or somebody removed it."""
        ...

    def transaction_id(self) -> CompiledSQL:
        """One row with the ID of the current transaction, as text."""
        ...

    def position(self) -> CompiledSQL:
        """One row with the log position everything committed so far is before, as text."""
        ...

    def commit(self) -> CompiledSQL: ...

    def rollback(self) -> CompiledSQL: ...
