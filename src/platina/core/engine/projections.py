"""Running projections on events (design 4.10, ADR-0018)."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from platina.core.changes.fold import fold
from platina.core.changes.types import Op
from platina.core.plan.projections import ProjectionRecord, Projections
from platina.core.planner.upserts import ReadModelRow

type Rows = dict[tuple[type[object], object], ReadModelRow]
"""What events do to the read models, by read model and key."""


def read_model_rows(
    events: Sequence[object], projections: Projections, /
) -> tuple[ReadModelRow, ...]:
    """What the events do to the read models, each row once. The projections run in the order of
    the events, those of one event in registry order; one that returns no operation writes no row."""
    rows: Rows = {}
    for event in events:
        for record in projections.get(type(event), ()):
            project(event, record, rows)
    return tuple(rows.values())


def project(event: object, record: ProjectionRecord, rows: Rows, /) -> None:
    """Add to ``rows`` what ``event`` does through ``record``. An exception leaves them as they
    were."""
    ops = record.invoke(event)
    if ops:
        key = _one_form(record.key(event))
        at = record.target.cls, key
        rows[at] = _met(rows.get(at), record, key, ops)


def _one_form(key: object) -> object:
    """Two times that are one moment can differ in Python, when a clock is set back in one of
    their zones. The database has one row for them."""
    return key.astimezone(UTC) if isinstance(key, datetime) else key


def _met(
    earlier: ReadModelRow | None, record: ProjectionRecord, key: object, ops: Sequence[Op[Any]]
) -> ReadModelRow:
    before = () if earlier is None else earlier.ops
    names = () if earlier is None else earlier.projections
    return ReadModelRow(
        record.target,
        record.starts,
        key,
        fold(before, ops),
        names if record.name in names else (*names, record.name),
    )
