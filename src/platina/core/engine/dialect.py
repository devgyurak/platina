"""The dialect port: what the engine asks of a database's SQL (design 10.6; ADR-0012).

``platina.sql`` implements it. The engine is its only caller: the load plan and the commit planner
give data, ``Node``s and ``Statement``s, and name no dialect.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from platina.core.expr.nodes import Node
from platina.core.plan.options import Isolation
from platina.core.planner.commit import Statement


class RemainingMs(Enum):
    """The parameter a runner replaces with what is left of the budget (``commands.with_budget``)."""

    REMAINING_MS = "REMAINING_MS"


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


class Dialect(Protocol):
    """SQL for the entities of one app."""

    @property
    def capabilities(self) -> DialectCapabilities: ...

    def read(self, node: Node, /) -> CompiledSQL:
        """A statement that reads rows (``platina.core.expr.selects``)."""
        ...

    def write(self, statement: Statement, /) -> CompiledSQL:
        """A statement of a commit plan."""
        ...

    def begin(self, isolation: Isolation, /) -> CompiledSQL: ...

    def budget(self) -> CompiledSQL:
        """Limit each later statement of the transaction to what is left of the run's budget.
        Its one parameter is ``REMAINING_MS``."""
        ...

    def claim(self, run_id: str, /) -> CompiledSQL:
        """Insert the run ID: a unique violation when a run with it committed. Never a read
        (design 8.3, the internal-table rule)."""
        ...

    def store_result(self, run_id: str, fingerprint: bytes, result: str, /) -> CompiledSQL:
        """Insert what a later run with the caller's key returns; ``result`` is JSON."""
        ...

    def stored_result(self, run_id: str, /) -> tuple[CompiledSQL, CompiledSQL, CompiledSQL]:
        """A READ COMMITTED transaction whose second statement reads the fingerprint and the
        transaction ID (as text) of the stored result; no row when there is none."""
        ...

    def transaction_id(self) -> CompiledSQL:
        """One row with the ID of the current transaction, as text."""
        ...

    def position(self) -> CompiledSQL:
        """One row with the log position everything committed so far is before, as text."""
        ...

    def commit(self) -> CompiledSQL: ...

    def rollback(self) -> CompiledSQL: ...
