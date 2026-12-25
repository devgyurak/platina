"""An entity with a column of every kind, for the strategies of the test kit (#27)."""

from collections.abc import Callable, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, cast

from hypothesis import Phase, find, settings
from hypothesis import strategies as st

from platina import (
    Col,
    Entity,
    Id,
    Owned,
    Rel,
    column,
    embedded,
    fk,
    many_to_one,
    one_to_many,
    owns_many,
    parent_fk,
    pk,
    value,
    version_column,
)
from platina.core.changes.types import Op
from platina.core.expr.refs import ColumnRef
from platina.core.model.fields import column_ref
from platina.core.model.layout import layout_of
from platina.core.snapshot.storage import LoadedRow, state_of
from platina.testing.strategies import snapshots


class Mood(StrEnum):
    GOOD = "good"
    BAD = "bad"


@value
class Range:
    low: Col[int]
    unit: Col[str] = column(length=3)


class Everything(Entity, table="everything"):
    id: Col[Id[Everything]] = pk()
    whole: Col[int]
    ratio: Col[float]
    price: Col[Decimal]
    flag: Col[bool]
    name: Col[str]
    code: Col[str] = column(length=4)
    day: Col[date]
    at: Col[datetime]
    mood: Col[Mood]
    maybe: Col[int | None]
    limits: Col[Range] = embedded(prefix="limits_")
    version: Col[int] = version_column()


class Team(Entity, table="teams", aggregate_root=True):
    id: Col[Id[Team]] = pk()
    members: Rel[list[Member]] = one_to_many(lambda: Member.team_id)
    seats: Owned[list[Seat]] = owns_many(lambda: Seat.team_id)


class Member(Entity, table="members", aggregate_root=True):
    """A member may be in no team."""

    id: Col[Id[Member]] = pk()
    team_id: Col[Id[Team] | None] = fk(lambda: Team)


class Seat(Entity, table="seats"):
    id: Col[int] = pk(generated="identity")
    team_id: Col[Id[Team]] = parent_fk(lambda: Team)
    marks: Rel[list[Mark]] = one_to_many(lambda: Mark.seat_id)


class Mark(Entity, table="marks", aggregate_root=True):
    """A row two relations below a team."""

    id: Col[int] = pk(generated="identity")
    seat_id: Col[int] = fk(lambda: Seat)
    share: Col[float]


class Person(Entity, table="people", aggregate_root=True):
    """A row with its own class above and below it, and two relations of one class."""

    id: Col[int] = pk(generated="identity")
    boss_id: Col[int | None] = fk(lambda: Person)
    boss: Rel[Person | None] = many_to_one(via=lambda: Person.boss_id)
    reports: Rel[list[Person]] = one_to_many(lambda: Person.boss_id)
    sent: Rel[list[Letter]] = one_to_many(lambda: Letter.sender_id)
    received: Rel[list[Letter]] = one_to_many(lambda: Letter.receiver_id)


class Letter(Entity, table="letters", aggregate_root=True):
    id: Col[int] = pk(generated="identity")
    sender_id: Col[int | None] = fk(lambda: Person)
    receiver_id: Col[int | None] = fk(lambda: Person)
    receiver: Rel[Person | None] = many_to_one(via=lambda: Letter.receiver_id)


def simplest[T](
    strategy: st.SearchStrategy[T], wanted: Callable[[T], bool] = lambda one: True
) -> T:
    """What Hypothesis shrinks to, or ``NoSuchExample``. Without its "explain" phase, which traces
    the interpreter and so belongs to one thread."""
    phases = (Phase.generate, Phase.shrink)
    return find(strategy, wanted, settings=settings(max_examples=2000, phases=phases))


def people() -> st.SearchStrategy[Person]:
    """A person with a boss, two reports and two letters each way, the reports with the same."""

    def two(rows: st.SearchStrategy[Any]) -> st.SearchStrategy[list[Any]]:
        return st.lists(rows, min_size=2, max_size=2)

    letters = two(snapshots(Letter))
    report = snapshots(Person, reports=two(snapshots(Person)), sent=letters, received=letters)
    boss = snapshots(Person, sent=letters)
    return snapshots(Person, boss=boss, reports=two(report), sent=letters, received=letters)


def contradictions(row: Entity) -> list[str]:
    """What no database could hold: two rows of a class with one key, and a row that does not
    point at the row it is loaded with."""
    found: list[str] = []
    seen: set[tuple[type, object]] = set()

    def visit(one: Any) -> None:
        cls = type(one)
        at = f"{cls.__name__} {one.id}"
        if (cls, one.id) in seen:
            found.append(f"{at} twice")
        seen.add((cls, one.id))
        state = state_of(one)
        assert isinstance(state, LoadedRow)
        for name in state.relations:
            column = column_ref(cast("Any", layout_of(cls).relations[name].target())).name
            related = getattr(one, name)
            if not isinstance(related, Sequence):
                if getattr(one, column) != related.id:
                    found.append(f"{at} has another {name}")
                visit(related)
                continue
            for child in related:
                if getattr(child, column) != one.id:
                    found.append(f"{type(child).__name__} {child.id} is of another row than {at}")
                visit(child)

    visit(row)
    return found


def columns_of(ops: Sequence[Op[object]]) -> set[str]:
    """The columns that some operations write."""
    return {op.ref.name for op in ops}


def refused(row: Everything, check: Callable[[ColumnRef, object, str], None]) -> list[str]:
    """The columns whose value ``check`` or a length refuses."""
    found = {name: getattr(row, name) for name in layout_of(Everything).names}
    if found["maybe"] is None:
        del found["maybe"]
    for name, one in found.items():
        check(ColumnRef(Everything, name), one, "drawn")
    texts = [name for name, text, most in _texts(row) if len(text) > most or "\0" in text]
    return texts if row.ratio == row.ratio else [*texts, "ratio"]  # NaN is not equal to itself


def _texts(row: Everything) -> list[tuple[str, str, int]]:
    return [("name", row.name, 10_000), ("code", row.code, 4), ("unit", row.limits.unit, 3)]
