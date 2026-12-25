"""Sample records of the sealed entity map (``platina.core.schema.entities``, #9 part E2), built
by hand so the schema tests do not depend on seal."""

from uuid import UUID

from platina.core.schema.entities import (
    ColumnInfo,
    EntityInfo,
    EntityMap,
    EventField,
    EventInfo,
    RelationInfo,
)
from platina.core.schema.mapping import ColumnType


class Sample:
    """A class the sample records describe; never a declaration."""


KEY = ColumnInfo(
    name="id",
    path=("id",),
    type=ColumnType("uuid"),
    nullable=False,
    role="pk",
    references=None,
    generated="uuid7",
)

PART = ColumnInfo(
    name="total_amount",
    path=("total", "amount"),
    type=ColumnType("numeric"),
    nullable=False,
    role="column",
)
"""A part of an embedded value: its field path has two names."""

RELATION = RelationInfo(
    name="parent",
    kind="many_to_one",
    target=Sample,
    key=("parent_id",),
    nullable=True,
    order_by=None,
)

ENTITY = EntityInfo(
    cls=Sample,
    table="samples",
    aggregate_root=True,
    key="id",
    columns=(KEY, PART),
    relations=(RELATION,),
    root=None,
)

EVENT = EventInfo(
    cls=Sample,
    name="tests.Sample",
    aggregate=Sample,
    aggregate_field="sample_id",
    fields=(EventField("sample_id", UUID, ColumnType("uuid")),),
)

EMPTY = EntityMap(entities=(), events=())

SAMPLE_MAP = EntityMap(entities=(ENTITY,), events=(EVENT,))
