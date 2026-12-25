"""The rows of the event log that a commit appends, and the order of an aggregate's events
(design 8.4, ADR-0018).

An event carries the ``version`` its aggregate root has once the run has committed. Two runs that
write one root get different versions, and the second waits for the first, so the version orders
the events of an aggregate; ``position`` orders those of one run.
"""

from collections import defaultdict
from dataclasses import dataclass
from typing import Final

from platina.core.changes.record import Record, RowInsert, RowWrite
from platina.core.planner.payload import payload_of
from platina.core.planner.rows import FIRST_VERSION, row_values
from platina.core.schema.entities import EntityInfo, EntityMap, EventInfo

UNORDERED: Final = 0
"""The ``aggregate_version`` of an event declared ``ordered=False``."""


@dataclass(frozen=True, slots=True)
class EventRow:
    """``version`` is ``None`` when only the database can say it: the root is in ``bumps``."""

    info: EventInfo
    key: object
    version: int | None
    payload: str


@dataclass(frozen=True, slots=True)
class Bump:
    """Roots that have an event and no other write: their ``version`` still moves, so that the
    row is what the runs that emit such events wait for."""

    entity: EntityInfo
    keys: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class AppendEvents:
    """One statement that writes ``bumps`` and appends ``rows`` in their order. A root that has no
    row is an error of the database."""

    rows: tuple[EventRow, ...]
    bumps: tuple[Bump, ...]


def plan_events(record: Record, entities: EntityMap, /) -> tuple[AppendEvents, ...]:
    """The statement for the events of ``record``; none without an event."""
    if not record.events:
        return ()
    written = {_root(write, entities): _version(write, entities) for write in record.writes}
    rows: list[EventRow] = []
    alone: dict[type[object], dict[object, None]] = defaultdict(dict)
    for event in record.events:
        info = entities.event(type(event))
        key = vars(event)[info.aggregate_field]
        payload = payload_of(info, event)
        version = written.get((info.aggregate, key)) if info.ordered else UNORDERED
        if version is None:
            alone[info.aggregate][key] = None
        rows.append(EventRow(info, key, version, payload))
    bumps = (Bump(entities.entity(cls), tuple(keys)) for cls, keys in alone.items())
    return (AppendEvents(tuple(rows), tuple(bumps)),)


def _root(write: RowWrite, entities: EntityMap) -> tuple[type[object], object]:
    info = entities.entity(type(write.row))
    return info.cls, row_values(info, write.row)[info.key]


def _version(write: RowWrite, entities: EntityMap) -> int | None:
    """The version after ``write``. A deleted root's last event has the version its row would
    have had."""
    if isinstance(write, RowInsert):
        return FIRST_VERSION
    info = entities.entity(type(write.row))
    name = info.version
    found = None if name is None else row_values(info, write.row)[name]
    return found + 1 if isinstance(found, int) else None
