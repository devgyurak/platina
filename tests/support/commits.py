"""A small shop with every constraint the commit planner orders by, and a reference database for
its laws (#15, design 11.3).

``Node`` rows form trees and hold a unique ``slot``. ``Team`` and ``Club`` are aggregates that point
at each other's rows, at their own children and at a ``Node``; their children have a unique
``code``, and a ``Seat`` points at a ``Member`` beside it. A ``Case`` owns ``Badge`` rows, which
have a column the database fills. The reference database knows only foreign keys and unique columns: it applies one
statement at a time and says what each breaks, as PostgreSQL does with ``NO ACTION`` keys.

This module must not use ``from __future__ import annotations``: ``Entity`` rejects string
annotations.
"""

import itertools
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import reduce
from typing import Any, Final, cast
from uuid import UUID

from hypothesis import assume
from hypothesis import strategies as st

from platina import (
    Changes,
    Col,
    CommitCycle,
    Entity,
    Id,
    Owned,
    column,
    embedded,
    fk,
    insert,
    owns_many,
    parent_fk,
    pk,
    server_now,
    step,
    value,
    version_column,
)
from platina.core.changes.changes import record_of
from platina.core.planner.commit import (
    CommitPlan,
    DeleteRows,
    InsertRows,
    Statement,
    UpdateRows,
    plan_commit,
)
from platina.core.schema.entities import EntityMap
from platina.core.snapshot.ids import fallback_id, installed
from platina.core.snapshot.moves import step_scope
from platina.core.snapshot.shape import shape_of
from platina.core.snapshot.storage import LoadedRow, instance_of
from tests.support.seal import seal_classes


@value
class Place:
    x: Col[int]
    y: Col[int]


class Node(Entity, table="nodes"):
    id: Col[Id[Node]] = pk()
    parent_id: Col[Id[Node] | None] = fk(lambda: Node, default=None)
    slot: Col[int | None] = column(unique=True, default=None)
    note: Col[int] = column(default=0)


class Team(Entity, table="teams", aggregate_root=True):
    id: Col[Id[Team]] = pk()
    node_id: Col[Id[Node] | None] = fk(lambda: Node, default=None)
    captain_id: Col[Id[Member] | None] = fk(lambda: Member, default=None)
    club_id: Col[Id[Club] | None] = fk(lambda: Club, default=None)
    version: Col[int] = version_column()
    members: Owned[list[Member]] = owns_many(lambda: Member.team_id)
    seats: Owned[list[Seat]] = owns_many(lambda: Seat.team_id)


class Member(Entity, table="members"):
    id: Col[Id[Member]] = pk()
    team_id: Col[Id[Team]] = parent_fk(lambda: Team)
    node_id: Col[Id[Node] | None] = fk(lambda: Node, default=None)
    buddy_id: Col[Id[Member] | None] = fk(lambda: Member, default=None)
    code: Col[int | None] = column(unique=True, default=None)


class Seat(Entity, table="seats"):
    id: Col[Id[Seat]] = pk()
    team_id: Col[Id[Team]] = parent_fk(lambda: Team)
    member_id: Col[Id[Member] | None] = fk(lambda: Member, default=None)


class Club(Entity, table="clubs", aggregate_root=True):
    id: Col[Id[Club]] = pk()
    member_id: Col[Id[Member] | None] = fk(lambda: Member, default=None)
    number: Col[int | None] = column(unique=True, default=None)
    place: Col[Place] = embedded(prefix="place_")
    halls: Owned[list[Hall]] = owns_many(lambda: Hall.club_id)


class Hall(Entity, table="halls"):
    id: Col[Id[Hall]] = pk()
    club_id: Col[Id[Club]] = parent_fk(lambda: Club)
    member_id: Col[Id[Member] | None] = fk(lambda: Member, default=None)
    code: Col[int | None] = column(unique=True, default=None)


class Case(Entity, table="cases", aggregate_root=True):
    id: Col[Id[Case]] = pk()
    badges: Owned[list[Badge]] = owns_many(lambda: Badge.case_id)


class Badge(Entity, table="badges"):
    id: Col[Id[Badge]] = pk()
    case_id: Col[Id[Case]] = parent_fk(lambda: Case)
    made_at: Col[datetime] = column(server_default=server_now())


CLASSES: Final[tuple[type[Entity], ...]] = (Node, Team, Member, Seat, Club, Hall)
"""The tables of the reference database."""
SEALED: Final[EntityMap] = seal_classes(*CLASSES, Case, Badge, Place)


def key(number: int) -> UUID:
    """A version-7 ID, as a run makes them."""
    return UUID(int=(number << 80) | (0x7 << 76) | (0b10 << 62) | number)


def row[E](cls: type[E], number: int, /, **values: object) -> E:
    """A loaded row with the key ``key(number)``; a column not given is ``None``."""
    given: dict[str, object] = {"id": key(number), "version": 1, "note": 0, **values}
    names = shape_of(cls).names
    if cls is Club:
        given.setdefault("place", Place(x=0, y=0))
    return instance_of(cls, LoadedRow(tuple(given.get(name) for name in names)))


def new[E](make: Callable[[], E], number: int) -> E:
    """``make()``, the row getting the key ``key(number)``."""
    with installed(lambda: key(number)):
        return make()


def plan(*changes: Changes) -> CommitPlan:
    """The plan of ``changes`` written in one step."""
    with step_scope():
        return plan_commit(record_of(reduce(lambda a, b: a + b, changes, Changes())), SEALED)


def shown(planned: CommitPlan) -> list[str]:
    """Each statement in one line, keys as their numbers."""
    return [_shown(statement) for statement in planned.statements]


def _shown(statement: Statement) -> str:
    match statement:
        case InsertRows(entity, columns, rows):
            names = ",".join(column.name for column in columns)
            return f"insert {entity.table}({names}) {_rows(rows)}"
        case UpdateRows(entity, columns, version, rows):
            names = ",".join(f"{one.name}{'+' if kind == 'add' else ''}" for one, kind in columns)
            return f"update {entity.table}({names}){' bump' if version else ''} {_rows(rows)}"
        case DeleteRows(targets):
            return "delete " + " + ".join(
                f"{one.entity.table}.{one.column.name} {_rows([one.keys])}" for one in targets
            )


def _rows(rows: Iterable[tuple[object, ...]]) -> str:
    return " ".join("(" + ",".join(map(_value, values)) + ")" for values in rows)


def _value(one: object) -> str:
    return f"#{one.int & 0xFFFF}" if isinstance(one, UUID) else str(one)


# --------------------------------------------------------------------------- reference database

type Table = dict[Any, dict[str, Any]]
type Database = dict[type[object], Table]


def execute(database: Database, statement: Statement) -> Database:
    """The tables after ``statement``, checked only by :func:`broken`."""
    after = {cls: {k: dict(v) for k, v in table.items()} for cls, table in database.items()}
    match statement:
        case InsertRows(entity, columns, rows):
            for values in rows:
                given = dict(zip((c.name for c in columns), values, strict=True))
                after[entity.cls][given["id"]] = given
        case UpdateRows(entity, columns, version, rows):
            for row_key, *values in rows:
                target = after[entity.cls][row_key]
                for (one, kind), item in zip(columns, values, strict=True):
                    target[one.name] = item if kind == "to" else target[one.name] + item
                if version is not None:
                    target[version] += 1
        case DeleteRows(targets):
            for one in targets:
                table = after[one.entity.cls]
                after[one.entity.cls] = {
                    k: v for k, v in table.items() if v[one.column.name] not in one.keys
                }
    return after


def broken(before: Database, after: Database) -> list[str]:
    """What a statement breaks. A foreign key is checked when the statement ends; a unique column
    row by row, in an order nobody knows, so no row may take what another held when it began."""
    found: list[str] = []
    for info in map(SEALED.entity, CLASSES):
        rows, held = after[info.cls], before[info.cls]
        for one in info.columns:
            values = {k: v[one.name] for k, v in rows.items() if v[one.name] is not None}
            if one.references is not None:
                found += [
                    f"foreign key {info.table}.{one.name}"
                    for target in values.values()
                    if target not in after[one.references]
                ]
            if one.unique:
                taken = {v[one.name]: k for k, v in held.items() if v[one.name] is not None}
                found += [
                    f"unique {info.table}.{one.name}"
                    for k, item in values.items()
                    if taken.get(item, k) != k
                ]
                if len(set(values.values())) < len(values):
                    found.append(f"unique {info.table}.{one.name}")
    return found


@dataclass(frozen=True)
class Commit:
    """A valid database, writes to it that leave it valid, and what they leave."""

    database: Database
    changes: tuple[Changes, ...]
    expected: Database


@dataclass(frozen=True)
class Replayed:
    violations: tuple[str, ...]
    final: Database


def replay(commit: Commit, planned: CommitPlan) -> Replayed:
    database, violations = commit.database, []
    for statement in planned.statements:
        after = execute(database, statement)
        violations += broken(database, after)
        database = after
    return Replayed(tuple(violations), database)


def planned_or_none(commit: Commit) -> CommitPlan | None:
    try:
        return plan(*commit.changes)
    except CommitCycle:
        return None


def has_an_order(commit: Commit) -> bool:
    """Whether some order of the single rows keeps the database valid after each, tried one by
    one; rows that are deleted may go together. An increment of a ``version`` alone breaks nothing,
    so it is left out."""
    try:
        written = [one for change in commit.changes for one in plan(change).statements]
    except CommitCycle:  # a new root and its child that point at each other
        return False
    singles = [one for one in written if not isinstance(one, UpdateRows) or one.columns]
    deletes = [one for one in singles if isinstance(one, DeleteRows)]
    others = [one for one in singles if not isinstance(one, DeleteRows)]
    together = [
        DeleteRows(tuple(target for one in group for target in one.targets))
        for size in range(2, len(deletes) + 1)
        for group in itertools.combinations(deletes, size)
    ]
    choices = [singles] + [
        [*others, *(one for one in deletes if one.targets[0] not in merged.targets), merged]
        for merged in together
    ]
    return any(
        not replay(commit, CommitPlan(order)).violations
        for choice in choices
        for order in itertools.permutations(choice)
    )


# --------------------------------------------------------------------------- generated commits

_COUNT: Final = 3
_FIRST: Final = {Node: 0, Team: 10, Member: 20, Club: 30, Hall: 40, Seat: 50}
_PARENT: Final[dict[type[object], str]] = {Member: "team_id", Seat: "team_id", Hall: "club_id"}
_UNIQUE: Final[dict[type[object], str]] = {
    Node: "slot",
    Member: "code",
    Club: "number",
    Hall: "code",
}
_OWNED: Final[dict[type[object], tuple[type[object], Any]]] = {
    Member: (Team, Team.members),
    Seat: (Team, Team.seats),
    Hall: (Club, Club.halls),
}
"""The root of each child and the relation that owns it."""


@st.composite
def databases(draw: st.DrawFn, classes: Sequence[type[object]]) -> Database:
    """Up to three rows of each class whose foreign keys and unique columns are valid."""
    keys = {
        cls: [key(_FIRST[cls] + n) for n in range(draw(st.integers(0, _COUNT)))]
        if cls in classes
        else []
        for cls in _FIRST
    }
    for child, name in _PARENT.items():
        info = SEALED.entity(child)
        if not keys[cast(Any, info.column(name).references)]:
            keys[child] = []
    database: Database = {}
    for cls in _FIRST:
        rows = {one: _drawn(draw, cls, one, keys) for one in keys[cls]}
        name = _UNIQUE.get(cls)
        if name is not None:
            values = draw(st.permutations([*range(4), None, None]))
            for values_of_row, item in zip(rows.values(), values, strict=False):
                values_of_row[name] = item
        database[cls] = dict(rows)
    return database


def _drawn(
    draw: st.DrawFn, cls: type[object], row_key: UUID, keys: dict[type[object], list[UUID]]
) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for one in SEALED.entity(cls).columns:
        if one.role == "pk":
            values[one.name] = row_key
        elif one.references is not None:
            pool = keys[one.references]
            options = pool if one.role == "parent_fk" else [None, *pool]
            values[one.name] = draw(st.sampled_from(options))
        else:
            values[one.name] = None if one.unique else 1
    return values


def _entity(cls: type[object], values: dict[str, Any]) -> Any:
    fields = {k: v for k, v in values.items() if not k.startswith("place_")}
    if cls is Club:
        fields["place"] = Place(x=values["place_x"], y=values["place_y"])
    return instance_of(cls, LoadedRow(tuple(fields[name] for name in shape_of(cls).names)))


@st.composite
def commits(
    draw: st.DrawFn,
    classes: Sequence[type[object]] = tuple(_FIRST),
    most: int = 6,
    *,
    delete_roots: bool = True,
) -> Commit:
    """Writes of rows of ``classes``, one change per row; a child of a new root is in the change
    that inserts the root."""
    database = draw(databases(classes))
    everything = [(cls, one) for cls in classes for one in database[cls]]
    fresh = [(cls, key(_FIRST[cls] + 5 + n)) for cls in classes for n in range(2)]
    chosen = draw(
        st.lists(st.sampled_from([*everything, *fresh]), min_size=1, max_size=most, unique=True)
    )
    deleted = {
        (cls, one)
        for cls, one in chosen
        if one in database[cls]
        and (delete_roots or cls not in (Team, Club))
        and draw(st.sampled_from([True, False, False]))
    }
    gone_roots = {one for cls, one in deleted if cls in (Team, Club)}
    parents = _parents_of_new_children(draw, chosen, database, gone_roots)
    chosen = [
        (cls, one)
        for cls, one in chosen
        if cls not in _PARENT or one in database[cls] or one in parents
    ]
    expected: Database = {
        cls: {one: dict(values) for one, values in table.items()} for cls, table in database.items()
    }
    pools = {
        cls: [*database[cls], *(k for c, k in chosen if c is cls and k not in database[cls])]
        for cls in _FIRST
    }
    changes: list[Changes] = []
    children: dict[UUID, list[Any]] = defaultdict(list)
    """The new children of each new root, as operations of its relations."""
    # The children first: those of a new root are arguments of its insert.
    with step_scope():
        for cls, one in sorted(chosen, key=lambda item: item[0] not in _PARENT):
            old = database[cls].get(one)
            parent = _PARENT.get(cls)
            if parent is not None and old is not None and old[parent] in gone_roots:
                continue
            if (cls, one) in deleted and old is not None:
                del expected[cls][one]
                changes.append(_deleted(cls, old, parent, database))
                continue
            written = _written(draw, cls, one, old, pools, parents.get(one))
            expected[cls][one] = written
            if old is not None:
                changes.append(_change(cls, one, old, written, parent, database))
                continue
            made = _made(cls, one, written, parent)
            if parent is None:
                changes.append(insert(made, *children[one]))
            elif written[parent] in database[_OWNED[cls][0]]:
                add = lambda relation, made=made: relation.add(made)  # noqa: E731
                changes.append(_through_root(cls, written, parent, database, add))
            else:
                children[written[parent]].append(_OWNED[cls][1].add(made))
    for child, name in _PARENT.items():
        expected[child] = {k: v for k, v in expected[child].items() if v[name] not in gone_roots}
    for team in _written_teams(chosen, database, expected):
        expected[Team][team]["version"] += 1
    assume(changes and not broken(expected, expected))
    return Commit(database, tuple(draw(st.permutations(changes))), expected)


def _parents_of_new_children(
    draw: st.DrawFn,
    chosen: list[tuple[Any, UUID]],
    database: Database,
    gone_roots: set[UUID],
) -> dict[UUID, UUID]:
    """A root for each new child that can have one: it is in the database and stays, or is new."""
    found: dict[UUID, UUID] = {}
    for cls, one in chosen:
        if cls in _PARENT and one not in database[cls]:
            root = _OWNED[cls][0]
            new_roots = (k for c, k in chosen if c is root and k not in database[root])
            options = [*(k for k in database[root] if k not in gone_roots), *new_roots]
            if options:
                found[one] = draw(st.sampled_from(options))
    return found


def _written_teams(
    chosen: list[tuple[Any, UUID]], database: Database, expected: Database
) -> set[UUID]:
    """The teams that were there and stay, and were written themselves or through a child."""
    written = {one for cls, one in chosen if cls is Team}
    for cls, one in chosen:
        if cls in (Member, Seat):
            values = database[cls].get(one) or expected[cls].get(one)
            written |= {values["team_id"]} if values else set()
    return written & database[Team].keys() & expected[Team].keys()


def _written(
    draw: st.DrawFn,
    cls: type[object],
    one: UUID,
    old: dict[str, Any] | None,
    pools: dict[type[object], list[Any]],
    root: UUID | None,
) -> dict[str, Any]:
    if old is not None:
        written = dict(old)
    else:
        keys: dict[type[object], list[UUID]] = {c: [] for c in _FIRST}
        written = _drawn(draw, cls, one, keys if root is None else {**keys, _OWNED[cls][0]: [root]})
    for column_info in SEALED.entity(cls).columns:
        if column_info.role == "fk" and column_info.references is not None:
            options = [written[column_info.name], None, *pools[column_info.references]]
            written[column_info.name] = draw(st.sampled_from(options))
        elif column_info.unique:
            written[column_info.name] = draw(st.sampled_from([None, *range(5)]))
        elif column_info.name == "note":
            written["note"] += draw(st.integers(0, 1))
    return written


def _made(cls: type[object], one: UUID, written: dict[str, Any], parent: str | None) -> Any:
    fields = {
        k: v
        for k, v in written.items()
        if k not in ("id", "version", parent) and not k.startswith("place_")
    }
    if cls is Club:
        fields["place"] = Place(x=1, y=1)
    return new(lambda: cast(Any, cls)(**fields), one.int & 0xFFFF)


def _deleted(
    cls: type[object], old: dict[str, Any], parent: str | None, database: Database
) -> Changes:
    entity = _entity(cls, old)
    if parent is None:
        return cast(Changes, entity.delete())
    return _through_root(cls, old, parent, database, lambda relation: relation.remove(entity))


def _change(
    cls: type[object],
    one: UUID,
    old: dict[str, Any],
    written: dict[str, Any],
    parent: str | None,
    database: Database,
) -> Changes:
    access = cast(Any, cls)
    ops = [
        access.note.add(written["note"] - old["note"])
        if name == "note"
        else getattr(access, name).to(written[name])
        for name in written
        if written[name] != old[name] or name in ("note", "node_id", "member_id")
        if name in shape_of(cls).names and name not in ("id", "version", parent)
    ]
    entity = _entity(cls, old)
    if parent is None:
        return cast(Changes, entity.set(*ops))
    return _through_root(cls, old, parent, database, lambda relation: relation.update(entity, *ops))


def _through_root(
    cls: type[object],
    old: dict[str, Any],
    parent: str,
    database: Database,
    op: Callable[[Any], Any],
) -> Changes:
    """A write of a child. Its root is another object for the same row, with the same values: the
    root may have a write of its own, and the planner orders by what the row held."""
    root, relation = _OWNED[cls]
    entity: Any = _entity(root, database[root][old[parent]])
    return cast(Changes, entity.set(op(relation)))


def shifted_slots(count: int) -> tuple[Changes, ...]:
    """Each row takes the slot of the next one, so there is one order: the last row first."""
    return tuple(row(Node, n, slot=n).set(Node.slot.to(n + 1)) for n in range(count))


@step
def rename(team: Team, member: Member) -> Changes:
    """Writes a child of ``team``."""
    return team.set(Team.members.update(member, Member.code.to(9)))


@step
def drop(team: Team) -> Changes:
    return team.delete()


@step
def add_badges(case: Case) -> Changes:
    return case.set(Case.badges.add(new(Badge, 3)), Case.badges.add(new(Badge, 4)))


@step
def date_the_first(case: Case) -> Changes:
    first = case.badges[0]
    return case.set(Case.badges.update(first, Badge.made_at.to(datetime(2026, 1, 1, tzinfo=UTC))))


def with_a_test_id[E](make: Callable[[], E]) -> E:
    """``make()`` as it is built outside a run."""
    with installed(fallback_id):
        return make()
