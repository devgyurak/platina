"""Declarations and helpers for the write verbs, ``+`` and ``chain`` (#13).

``Cart`` has every kind of column an operation writes and two owned collections: ``lines`` with a
client-generated key and ``ticks`` with an ``identity`` key, which has no value before commit.
``Rows`` is the reference model of the laws: a table as a dictionary, written by a second, simple
implementation of what a change does, so that it shares nothing with ``changes.fold``.

This module must not use ``from __future__ import annotations``: ``Entity`` rejects string
annotations.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, cast

from hypothesis import strategies as st

from platina import (
    Changes,
    Col,
    Entity,
    Id,
    MovedSnapshotAccess,
    Owned,
    StepResult,
    UsageError,
    column,
    embedded,
    emit,
    event,
    insert,
    owns_many,
    parent_fk,
    pk,
    step,
    version_column,
)
from platina.core.changes.chain import chain
from platina.core.changes.changes import record_of
from platina.core.changes.record import (
    ChildDelete,
    ChildInsert,
    Record,
    RowDelete,
    RowInsert,
    RowUpdate,
)
from platina.core.expr.refs import RelationRef
from platina.core.snapshot.ids import fallback_id, installed
from platina.core.snapshot.moves import step_scope
from platina.core.snapshot.partial import CountedRows, FilteredRows
from platina.core.snapshot.shape import shape_of
from platina.core.snapshot.storage import LoadedRow, ViewRow, instance_of, state_of
from tests.support.fields import Money
from tests.support.relations import Item, Post, User


class Cart(Entity, table="carts", aggregate_root=True):
    id: Col[Id[Cart]] = pk()
    note: Col[str | None] = column(default=None)
    count: Col[int]
    price: Col[Money] = embedded(prefix="price_")
    version: Col[int] = version_column()
    lines: Owned[list[Line]] = owns_many(lambda: Line.cart_id)
    ticks: Owned[list[Tick]] = owns_many(lambda: Tick.cart_id)


class Line(Entity, table="lines"):
    id: Col[Id[Line]] = pk()
    cart_id: Col[Id[Cart]] = parent_fk(lambda: Cart)
    count: Col[int]


class Tick(Entity, table="ticks"):
    id: Col[int] = pk(generated="identity")
    cart_id: Col[Id[Cart]] = parent_fk(lambda: Cart)
    count: Col[int]


@event(aggregate=lambda: CartChanged.cart_id)
class CartChanged:
    cart_id: Col[Id[Cart]]
    number: Col[int]


def cart_with(*counts: int, **fields: object) -> Cart:
    """A loaded cart with a line per count and no ticks."""
    lines = [Line.stub(count=count) for count in counts]
    given = {"count": 1, "price": Money(amount=Decimal(10)), "lines": lines, "ticks": [], **fields}
    return Cart.stub(**given)


def built[T](make: Callable[[], T]) -> T:
    """``make()`` with the fallback ID source: a new entity outside a step."""
    with installed(fallback_id):
        return make()


def new_line(count: int = 1) -> Line:
    return built(lambda: Line(count=count))


def new_tick(count: int = 1) -> Tick:
    return built(lambda: Tick(count=count))


def new_cart() -> Cart:
    return built(lambda: Cart(count=1, price=Money(amount=Decimal(1))))


def untyped_set(entity: Any, *ops: object) -> Changes:
    """``entity.set(*ops)`` with the types erased."""
    return cast(Changes, entity.set(*ops))


def untyped_insert(entity: Any, *children: Any) -> Changes:
    """``insert(entity, *children)`` with the types erased."""
    return insert(entity, *children)


def in_step[T](action: Callable[[], T]) -> T:
    with step_scope():
        return action()


# --------------------------------------------------------------------------- records as text


def shown(changes: Changes | StepResult) -> list[str]:
    """The writes as short text, children indented under their root's line."""
    lines: list[str] = []
    for write in record_of(changes).writes:
        name = type(write.row).__name__
        match write:
            case RowDelete():
                lines.append(f"delete {name}")
            case RowInsert(_, children):
                lines += [f"insert {name}", *map(_child, children)]
            case RowUpdate(_, ops, children):
                lines += [f"update {name} {_ops(ops)}".rstrip(), *map(_child, children)]
    return lines


def _child(child: Any) -> str:
    name = type(child.item).__name__
    match child:
        case ChildInsert(_, _, values):
            count = values[shape_of(type(child.item)).names.index("count")]
            return f"  add {name} count={count}"
        case ChildDelete():
            return f"  remove {name}"
        case _:
            return f"  update {name} {_ops(child.ops)}"


def _ops(ops: tuple[Any, ...]) -> str:
    return " ".join(f"{_path(op.ref)}{'=' if op.kind == 'to' else '+='}{op.value}" for op in ops)


def _path(ref: Any) -> str:
    return ref.name if ref.part is None else f"{ref.name}.{ref.part.name}"


# --------------------------------------------------------------------------- the reference model

type Rows = dict[tuple[str, object], dict[str, Any]]


def rows_of(cart: Cart) -> Rows:
    """The tables that hold ``cart`` and its loaded children."""
    rows: Rows = {("Cart", cart.id): _columns(cart)}
    for child in (*cart.lines, *cart.ticks):
        rows[type(child).__name__, _key(child)] = _columns(child)
    return rows


def _row(entity: object) -> LoadedRow:
    state = state_of(entity)
    return state.cell.row if isinstance(state, ViewRow) else cast(LoadedRow, state)


def _key(entity: Any) -> object:
    state = _row(entity)
    key = state.values[shape_of(type(entity)).key]
    return key if type(entity) is not Tick else ("tick", id(state.token))


def _columns(entity: Any, values: tuple[object, ...] | None = None) -> dict[str, Any]:
    found = _row(entity).values if values is None else values
    names = shape_of(type(entity)).names
    skipped = {"id", "version"}
    return {n: v for n, v in zip(names, found, strict=True) if n not in skipped}


def write_to(rows: Rows, record: Record) -> Rows:
    """``rows`` after ``record``."""
    tables = {key: dict(row) for key, row in rows.items()}
    for write in record.writes:
        cart = cast(Cart, write.row)
        key = ("Cart", _key(cart))
        if isinstance(write, RowDelete):
            tables = {k: r for k, r in tables.items() if k != key and r.get("cart_id") != key[1]}
            continue
        assert isinstance(write, RowUpdate)
        _write_columns(tables[key], write.ops)
        for child in write.children:
            name = type(child.item).__name__
            if isinstance(child, ChildInsert):
                found = shape_of(type(child.item))
                child_key = child.values[found.key] if name == "Line" else ("tick", id(child.item))
                tables[name, child_key] = _columns(child.item, child.values)
            elif isinstance(child, ChildDelete):
                del tables[name, _key(child.item)]
            else:
                _write_columns(tables[name, _key(child.item)], child.ops)
    return tables


def _write_columns(row: dict[str, Any], ops: tuple[Any, ...]) -> None:
    for op in ops:
        name = op.ref.name
        if op.ref.part is not None:
            assert op.kind == "add", "a path takes only an increment"
            old = row[name]
            row[name] = Money(amount=old.amount + op.value, currency=old.currency)
        else:
            row[name] = op.value if op.kind == "to" else row[name] + op.value


# --------------------------------------------------------------------------- steps as data


@dataclass(frozen=True)
class Action:
    """One write of a cart. ``index`` picks an existing child, if there is one."""

    kind: str
    number: int
    index: int = 0
    old: bool = False
    """Whether it is written through ``c.original(...)``, the row before the chain."""


ON_CART = ("count.to", "count.add", "note", "note.count", "price", "price.add", "nothing")
ON_CHILD = ("update.to", "update.add", "remove")


def _target(action: Action) -> str:
    """What an action writes: two actions of one step never write the same."""
    if action.kind in ON_CHILD:
        return f"child {action.index}"
    return action.kind.split(".")[0] if action.kind in ON_CART else f"{action.kind} {action.number}"


def _of(kinds: tuple[str, ...], indexes: int = 0) -> st.SearchStrategy[Action]:
    numbers, index = st.integers(-3, 3), st.integers(0, indexes)
    return st.builds(Action, st.sampled_from(kinds), numbers, index, st.booleans())


def steps() -> st.SearchStrategy[list[Action]]:
    """The writes of one step, without a conflict among them."""
    action = st.one_of(_of(ON_CART), _of(ON_CHILD, 4), _of(("line", "tick")))
    return st.lists(action, max_size=5, unique_by=_target)


def carts() -> st.SearchStrategy[Cart]:
    return st.lists(st.integers(0, 3), max_size=3).map(lambda counts: cart_with(*counts))


@step
def act(cart: Cart, old: Cart, actions: list[Action]) -> Changes:
    changes = Changes()
    for action in actions:
        changes += _changes(cart, old if action.old else cart, action)
    return changes


@step
def delete(cart: Cart) -> Changes:
    return cart.delete()


def _changes(latest: Cart, cart: Cart, action: Action) -> Changes:
    """What ``action`` writes to ``cart``: ``latest``, or the row before the chain."""
    number = action.number
    match action.kind:
        case "count.to":
            return cart.set(Cart.count.to(number))
        case "count.add":
            return cart.set(Cart.count.add(number))
        case "note":
            return cart.set(Cart.note.to(f"n{number}"))
        case "note.count":  # what a step reads has to be the latest value
            return cart.set(Cart.note.to(f"count {latest.count}"))
        case "price":
            return cart.set(Cart.price.to(Money(amount=Decimal(number), currency="USD")))
        case "price.add":
            return cart.set(Cart.price.path(Money.amount).add(Decimal(number)))
        case "line":
            return cart.set(Cart.lines.add(Line(count=number)))
        case "tick":
            return cart.set(Cart.ticks.add(Tick(count=number)))
        case "nothing":
            return cart.set()
        case _:
            return _child_changes(latest, cart, action)


def _child_changes(latest: Cart, cart: Cart, action: Action) -> Changes:
    there = {line.id for line in latest.lines}
    children: list[tuple[Any, Any]] = [
        *((Cart.lines, line) for line in cart.lines if line.id in there),
        *((Cart.ticks, tick) for tick in cart.ticks),
    ]
    if action.index >= len(children):
        return Changes()
    relation, child = children[action.index]
    count = type(child).count
    match action.kind:
        case "update.to":
            return cart.set(relation.update(child, count.to(action.number)))
        case "update.add":
            return cart.set(relation.update(child, count.add(action.number)))
        case _:
            return cart.set(relation.remove(child))


@dataclass(frozen=True)
class Outcome:
    """What a chain of steps gave, next to the reference model's answer."""

    shown: Rows
    """The rows of the view after the last step."""
    chained: Rows
    """The original rows with ``c.changes`` written once."""
    stepwise: Rows
    """The original rows with each step's own changes written in turn."""
    changes: Changes
    notes: tuple[object, object]
    """The note of the view, and the one it should have by the actions that write notes."""


def run_steps(cart: Cart, plans: list[list[Action]]) -> Outcome:
    before = rows_of(cart)
    records: list[Record] = []
    note: object = cart.note

    def recorded(cart: Cart, old: Cart, actions: list[Action]) -> StepResult:
        result = act(cart, old, actions)
        records.append(record_of(result))
        return result

    with step_scope(), chain(cart) as (c, view):
        for actions in plans:
            c.run(recorded, view, c.original(view), actions)
    stepwise = before
    for record, actions in zip(records, plans, strict=True):
        count = stepwise["Cart", cart.id]["count"]
        for action in actions:
            if action.kind.startswith("note"):
                note = f"n{action.number}" if action.kind == "note" else f"count {count}"
        stepwise = write_to(stepwise, record)
    chained = write_to(before, record_of(c.changes))
    return Outcome(rows_of(view), chained, stepwise, c.changes, (view.note, note))


def read_by_alias(cart: Cart, plans: list[list[Action]]) -> list[bool]:
    """After ``plans``, for the cart and each line under a name from before the chain, whether
    reading it is refused or gives the latest value."""
    lines = cart.lines
    with step_scope(), chain(cart) as (c, view):
        early = view.lines
        for actions in plans:
            c.run(act, view, c.original(view), actions)
        now = {line.id: line.count for line in view.lines}
        found = [refused(lambda: cart.count), refused(lambda: cart.lines)]
        for line in (*lines, *early):
            found.append(_never_stale(line, now))
    return found


def _never_stale(line: Line, now: dict[Id[Line], int]) -> bool:
    try:
        return now.get(line.id) == line.count
    except MovedSnapshotAccess:
        return True


def refused(read: Callable[[], object]) -> bool:
    """Whether ``read`` is refused because a chain has moved what it reads."""
    try:
        read()
    except MovedSnapshotAccess:
        return True
    return False


def rows_written(changes: Changes) -> list[int]:
    """How often each row and each child is written, for the "once per row" law."""
    counts: dict[object, int] = {}
    for write in record_of(changes).writes:
        keys: list[object] = [("Cart", _key(write.row))]
        if isinstance(write, RowUpdate):
            keys += [
                (type(c.item).__name__, id(c.item) if isinstance(c, ChildInsert) else _key(c.item))
                for c in write.children
            ]
        for key in keys:
            counts[key] = counts.get(key, 0) + 1
    return list(counts.values())


def delete_after(cart: Cart, plans: list[list[Action]]) -> Changes:
    """A chain of ``plans`` that ends by deleting the cart."""
    with step_scope(), chain(cart) as (c, view):
        for actions in plans:
            c.run(act, view, c.original(view), actions)
        c.run(delete, view)
    return c.changes


# --------------------------------------------------------------------------- chains of functions


def run_chain(given: tuple[Any, ...], *bodies: Callable[..., Changes]) -> tuple[Changes, Any]:
    """Run ``bodies``, each as a step on all of ``given``; the changes and the views (one view
    when one entity is given)."""
    with step_scope(), chain(*given) as (c, *views):
        for body in bodies:
            c.run(step(body), *views)
    return c.changes, views[0] if len(views) == 1 else tuple(views)


def in_block(given: tuple[Any, ...], action: Callable[..., Any]) -> Any:
    """``action(c, *views)`` inside the block."""
    with step_scope(), chain(*given) as (c, *views):
        return action(c, *views)


def after_block(given: tuple[Any, ...], action: Callable[..., Any]) -> Any:
    """``action(c, *views)`` in the same step, after the block."""
    with step_scope():
        with chain(*given) as (c, *views):
            pass
        return action(c, *views)


def after_run(given: Any, body: Callable[..., Changes], action: Callable[..., Any]) -> Any:
    """``action(c, *views)`` inside the block, after ``body`` ran on the views of ``given``: one
    entity or a tuple of them."""
    with step_scope(), chain(*(given if isinstance(given, tuple) else (given,))) as (c, *views):
        c.run(step(body), *views)
        return action(c, *views)


def after_a_step_that_cannot_follow(cart: Cart) -> tuple[list[str], int, int]:
    """The changes, the view and the number of events after a step that writes a deleted line, next
    to a valid write of another row and an event."""
    with step_scope(), chain(cart, cart_with()) as (c, view, other):
        line = c.original(view).lines[0]
        c.run(step(lambda cart: cart.set(Cart.lines.remove(cart.lines[0]))), view)
        try:
            c.run(
                step(
                    lambda cart, other: (
                        emit(changed(cart, 1))
                        + other.set(Cart.count.to(9))
                        + cart.set(Cart.count.to(9), Cart.lines.update(line, Line.count.to(9)))
                    )
                ),
                view,
                other,
            )
        except MovedSnapshotAccess:
            raise
        except UsageError:
            return shown(c.changes), view.count, len(record_of(c.changes).events)
    raise AssertionError("the write of a deleted line was accepted")


def changed(cart: Cart, number: int) -> CartChanged:
    return CartChanged(cart_id=cart.id, number=number)


def counts(children: list[Any]) -> list[int]:
    return [child.count for child in children]


def weights(rows: list[Any]) -> list[int]:
    return [row.weight for row in rows]


def positions(rows: list[Any]) -> list[int]:
    return [row.position for row in rows]


@step
def add_one(cart: Cart) -> Changes:
    return cart.set(Cart.count.add(1))


@step
def note_the_count(cart: Cart) -> Changes:
    return cart.set(Cart.note.to(str(cart.count)))


@step
def remove_line(cart: Cart, line: Line) -> Changes:
    return cart.set(Cart.lines.remove(line))


@step
def records_counts(seen: list[int], a: Cart, *, b: Cart) -> Changes:
    """Writes to ``a``, which a view refuses, so what it got is a snapshot."""
    seen += [a.count, b.count]
    return a.set(Cart.note.to("seen"))


def first_child_values(changes: Changes) -> tuple[object, ...]:
    """The values of the first child that ``changes`` adds."""
    write = cast(RowUpdate | RowInsert, record_of(changes).writes[0])
    return cast(ChildInsert, write.children[0]).values


def plus(left: object, right: object) -> object:
    """``left + right`` with the types erased."""
    return cast(Any, left) + right


@step
def rename_user(user: User) -> Changes:
    return user.set(User.name.to("b"))


def move(*given: object) -> None:
    """A chain that runs no step: the objects ``given`` are marked."""
    with chain(*given):
        pass


def other[E](entity: E) -> E:
    """Another object for the row of ``entity``."""
    return instance_of(type(entity), _row(entity))


def new_item() -> Item:
    total = Money(amount=Decimal(1), currency="KRW")
    return Item(sku="x", price=Decimal(1), position=1, total=total)


def rename_with_a_chain_of_its_own(user: User) -> None:
    with chain(user) as (c, user):
        c.run(rename_user, user)


# --------------------------------------------------------------------------- partial loads


def cart_holding(lines: object, *counts: int) -> Cart:
    """A loaded cart whose ``lines`` hold what a partial load leaves; ``counts``: the lines of a
    filtered load."""
    cart = cart_with(*counts)
    row = _row(cart)
    held = FilteredRows(cart.lines) if lines is FilteredRows else lines
    return instance_of(Cart, replace(row, relations={**row.relations, "lines": held}))


def lines_ref() -> RelationRef:
    return RelationRef(Cart, "lines")


def post_with_comments_counted(number: int) -> Post:
    post = Post.stub(comments=[])
    counted = CountedRows(RelationRef(Post, "comments"), number)
    return instance_of(Post, replace(_row(post), relations={"comments": counted}))


def line_of(cart: Cart) -> Line:
    """A loaded line of ``cart`` that another load read."""
    return Line.stub(cart_id=cart.id, count=1)
