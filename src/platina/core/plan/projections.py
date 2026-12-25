"""``ProjectionRecord``: a projection as the engine runs it (ADR-0018, ADR-0020), built by seal."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from platina.core.changes.types import Op
from platina.core.errors import SourceLocation
from platina.core.schema.entities import ColumnInfo, EntityInfo


@dataclass(frozen=True, slots=True)
class ProjectionRecord:
    """``name`` is the registry name. ``key`` and ``invoke`` take the event: the key of the row it
    writes, and the operations on that row, checked. ``starts`` has what a column of a new row
    holds when no operation wrote it, for the columns that neither are nullable nor filled by
    the database."""

    name: str
    location: SourceLocation | None
    event: type[object]
    target: EntityInfo
    starts: tuple[tuple[ColumnInfo, object], ...]
    key: Callable[[object], object]
    invoke: Callable[[object], tuple[Op[Any], ...]]


type Projections = Mapping[type[object], tuple[ProjectionRecord, ...]]
"""The projections of each event, in registry order."""


@dataclass(frozen=True, slots=True)
class SealedProjections:
    """The projections of an app: those a run writes itself, by event, and those that a consumer
    each writes from the event log (``mode="async"``)."""

    inline: Projections
    consumed: tuple[ProjectionRecord, ...]
