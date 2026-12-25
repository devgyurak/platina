"""The dialect port: what the engine asks of a database's SQL (design 10.6; ADR-0012).

``platina.sql`` implements it. The engine is its only caller: the load plan and the commit planner
give data, ``Node``s and ``Statement``s, and name no dialect.
"""

from dataclasses import dataclass
from typing import Protocol

from platina.core.expr.nodes import Node
from platina.core.planner.commit import Statement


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
