"""``chain``: the one way to connect steps (design 4.6, 10.8).

::

    with chain(order, wallet) as (c, order, wallet):  # rebound to the same names
        c.run(apply_coupon, order, coupon)
        c.run(pay, order, wallet, now)  # sees the order with the coupon applied
    return c.changes

The names inside the block are **views** of the latest state. Each step gets immutable snapshots of
that moment, and its changes are applied to the views before the next one. ``c.changes`` is the
difference to the original rows, each written once, with every event and every ``then`` in order.

What could be read stale raises instead: the originals and every object of a row that a step changed
are marked as moved, and a loaded relation whose rows a step may have changed is outdated.
"""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from typing import Any, cast

from platina.core.changes.bound import Bound
from platina.core.changes.changes import Changes, StepResult, changes_of, record_of
from platina.core.changes.fold import applied
from platina.core.changes.join import reject_inserted_twice, then
from platina.core.changes.record import (
    ChildDelete,
    ChildInsert,
    Record,
    RowDelete,
    RowId,
    RowInsert,
    RowWrite,
    child_id,
    row_id,
    write_id,
)
from platina.core.changes.types import Op
from platina.core.changes.writes import own_row
from platina.core.errors import ChainClosed, UsageError
from platina.core.schema.types import is_entity_class
from platina.core.snapshot.moves import in_step, is_moved, mark_moved, moved_now
from platina.core.snapshot.partial import CountedRows, ExistingRows, FilteredRows
from platina.core.snapshot.shape import RelationShape, shape_of
from platina.core.snapshot.storage import (
    OUTDATED,
    UNSET,
    Cell,
    LoadedRow,
    NewRow,
    ViewRow,
    instance_of,
    state_of,
)


def chain[*Ts](*snapshots: *Ts) -> ChainBlock[*Ts]:
    """Run steps one after the other on ``snapshots``: ``with chain(a, b) as (c, a, b):``."""
    return ChainBlock(*snapshots)


class ChainBlock[*Ts]:
    """The context manager ``chain(...)`` returns."""

    __slots__ = ("_chain", "_snapshots")

    def __init__(self, *snapshots: *Ts) -> None:
        self._snapshots = snapshots
        self._chain: Chain | None = None

    def __enter__(self) -> tuple[Chain, *Ts]:
        if self._chain is not None:
            raise UsageError("a chain is entered once", hint="write a new `with chain(...)` block")
        given: tuple[object, ...] = self._snapshots
        self._chain = Chain(given)
        views: Any = self._chain.__platina_views__
        return (self._chain, *views)

    def __exit__(self, *exc: object) -> None:
        if self._chain is not None:
            self._chain.__platina_close__()


class Chain:
    """``c``: runs the steps and collects their changes."""

    __slots__ = (
        "__platina_views__",
        "_after",
        "_cells",
        "_closed",
        "_copies",
        "_events",
        "_handed_out",
        "_moved_before",
        "_originals",
        "_settled",
        "_writes",
    )

    def __init__(self, snapshots: tuple[object, ...], /) -> None:
        self._cells: dict[RowId, Cell] = {}
        self._originals: dict[int, tuple[object, LoadedRow]] = {}
        self._handed_out: dict[int, object] = {}
        """Every related row that could be read so far and is not marked, by ``id()``: those of the
        originals and of the views. The use case may hold one under a name, also when the relation
        that gave it has become unreadable since."""
        self._moved_before = moved_now()
        self._copies = _Copies(self._moved_before, {id(item) for item in snapshots})
        self._writes: dict[RowId, RowWrite] = {}
        self._events: tuple[object, ...] = ()
        self._after: tuple[Bound, ...] = ()
        self._settled: tuple[object, ...] = ()
        self._closed = False
        if not in_step():
            raise UsageError(
                "chain(...) was called outside a step",
                hint="use it in a function decorated with @usecase or @step",
            )
        self.__platina_views__ = tuple(self._view(snapshot) for snapshot in snapshots)
        mark_moved(item for item in snapshots if item is not None)

    def _view(self, snapshot: object) -> object:
        if snapshot is None:  # an optional load that found no row
            return None
        cls = type(snapshot)
        row = _chainable(snapshot)
        key = row_id(snapshot)
        if key in self._cells:
            raise UsageError(
                f"chain(...) got one {cls.__qualname__} twice",
                entity=cls,
                hint="pass each row once",
            )
        # A related row that is passed to this chain too is marked, so the cell has one of its own.
        cell = self._cells[key] = Cell(self._copies.of(row))
        _collect_related(row, self._handed_out)
        view = instance_of(cls, ViewRow(cell))
        self._originals[id(cell)] = (snapshot, row)
        return view

    def run[**P](
        self, step: Callable[P, StepResult], /, *args: P.args, **kwargs: P.kwargs
    ) -> object:
        """Call ``step`` and give what it returned with ``Changes.returning(...)``. A view among
        the arguments is passed as the snapshot of this moment; one inside another argument, such
        as a list, stays a view. The value goes no further: the step that chains returns its
        own."""
        if self._closed:
            raise ChainClosed(
                "c.run(...) was called after the chain block",
                hint="run every step inside the `with chain(...)` block",
            )
        call = cast(Callable[..., object], step)  # any function can be passed at run time
        result = call(
            *(_frozen(value) for value in args),
            **{name: _frozen(value) for name, value in kwargs.items()},
        )
        if not isinstance(result, StepResult):
            raise UsageError(
                f"c.run(...) got a function that returned {type(result).__qualname__}, "
                "not the result of a step",
                hint="decorate the function with @step",
            )
        self._absorb(record_of(result))
        return result.value

    def original[E](self, view: E, /) -> E:
        """The row behind ``view`` as it was before the chain."""
        state = state_of(view) if is_entity_class(type(view)) else None
        found = self._originals.get(id(state.cell)) if isinstance(state, ViewRow) else None
        if found is None:
            raise UsageError(
                "c.original(...) takes an entity this chain returned",
                hint="`with chain(order) as (c, order): ... c.original(order)`",
            )
        # A copy: the original object, and those a step wrote, are marked as moved. What another
        # chain had changed before this one stays marked.
        return instance_of(type(view), _Copies(self._moved_before).of(found[1]))

    @property
    def changes(self) -> Changes:
        """The changes of the steps run so far, relative to the original rows."""
        writes = tuple(self._writes.values())
        return changes_of(Record(writes, self._events, self._settled, after=self._after))

    def __platina_close__(self) -> None:
        self._closed = True
        for cell in self._cells.values():
            cell.closed = True

    # ----------------------------------------------------------------------- one step's changes

    def _absorb(self, record: Record) -> None:
        """Take over a step's changes: all of them, or none when one cannot follow."""
        writes, settled = dict(self._writes), list(self._settled)
        for write in record.writes:
            key = write_id(write)
            merged, dropped = then(writes.get(key), write)
            settled += dropped
            if merged is None:
                writes.pop(key, None)
            else:
                writes[key] = merged
        settled += record.settled
        reject_inserted_twice(Record(tuple(writes.values()), settled=tuple(settled)))
        self._writes, self._settled = writes, tuple(settled)
        self._events += record.events
        self._after += record.after
        for cell in self._cells.values():
            _collect_related(cell.row, self._handed_out)
        effect = _Effect(record.writes)
        for key, cell in self._cells.items():
            cell.row = effect.on(key, cell.row)
        for held in self._handed_out.values():
            effect.see(held)
        mark_moved(effect.replaced)
        for replaced in effect.replaced:
            self._handed_out.pop(id(replaced), None)


type _Part = CountedRows | ExistingRows | FilteredRows


class _Effect:
    """What one step's writes do to the rows the chain shows."""

    def __init__(self, writes: tuple[RowWrite, ...], /) -> None:
        self.ops: dict[RowId, tuple[Op[Any], ...]] = {}
        """What the step wrote to the columns of a row. The latest values of the row take it, not
        those of the object the step wrote: ``c.original(...)`` gives an older one."""
        self.deleted: set[RowId] = set()
        self.added: dict[tuple[RowId, str], list[object]] = {}
        """The rows added to a root's owned relation."""
        self.written: list[tuple[RowId, tuple[object, ...], frozenset[str]]] = []
        """Rows that may now match another key: the row, its values, and the columns written (all
        of them for a new row)."""
        self.removed: dict[tuple[RowId, str], int] = {}
        """How many rows were deleted from a root's owned relation."""
        self.updated: set[tuple[RowId, str]] = set()
        """The owned relations with a row that was modified."""
        self.classes: set[type[object]] = set()
        """The classes of every row the step wrote."""
        self.replaced: list[object] = []
        """The snapshots whose rows changed: reading one again would be stale."""
        self._touched: set[RowId] = set()
        """The rows the step wrote, also those of which it wrote only a child."""
        self._after: dict[int, tuple[object, object]] = {}
        """Each related row met so far, by ``id()``, and the object that takes its place."""
        for write in writes:
            self._row(write)

    def _row(self, write: RowWrite) -> None:
        key = write_id(write)
        self.classes.add(key[0])
        if isinstance(write, RowInsert):
            self._inserted(key, _values(write.row))
            for added in write.children:
                self._inserted(child_id(added), added.values)
            return
        self.replaced.append(write.row)
        self._touched.add(key)
        if isinstance(write, RowDelete):
            self.deleted.add(key)
            owned_relations = (one for one in shape_of(key[0]).relations.values() if one.owned)
            self.classes.update(one.key().owner for one in owned_relations)
            return
        if write.ops:
            self._modified(key, write.row, write.ops)
        for child in write.children:
            self.classes.add(type(child.item))
            owned = (key, child.relation.name)
            if isinstance(child, ChildInsert):
                row = LoadedRow(child.values, token=child.item)
                item = instance_of(type(child.item), row)
                self.added.setdefault(owned, []).append(item)
                self._inserted(child_id(child), child.values)
                continue
            self.replaced.append(child.item)
            if isinstance(child, ChildDelete):
                self.deleted.add(child_id(child))
                self.removed[owned] = self.removed.get(owned, 0) + 1
            else:
                self.updated.add(owned)
                self._modified(child_id(child), child.item, child.ops)

    def _inserted(self, key: RowId, values: tuple[object, ...]) -> None:
        self.classes.add(key[0])
        self.written.append((key, values, frozenset(shape_of(key[0]).names)))

    def _modified(self, key: RowId, row: object, ops: tuple[Op[Any], ...]) -> None:
        self.ops[key] = ops
        values = applied(_values(row), shape_of(key[0]), ops)
        self.written.append((key, values, frozenset(op.ref.name for op in ops)))

    def on(self, key: RowId, row: LoadedRow) -> LoadedRow:
        """The row ``key`` after the step, with the related rows it holds."""
        shape, ops = shape_of(key[0]), self.ops.get(key)
        values = row.values if ops is None else applied(row.values, shape, ops)
        shapes = shape.relations
        relations = {
            name: self._relation(key, row.values, values, name, shapes[name], held)
            for name, held in row.relations.items()
        }
        same = values is row.values and all(
            relations[name] is row.relations[name] for name in relations
        )
        return row if same else replace(row, values=values, relations=relations)

    def _relation(
        self,
        key: RowId,
        before: tuple[object, ...],
        values: tuple[object, ...],
        name: str,
        shape: RelationShape,
        held: object,
    ) -> object:
        if held is OUTDATED:
            return held
        cls = key[0]
        if not shape.collection:
            index = shape_of(cls).names.index(shape.key().name)
            if before[index] != values[index]:
                return OUTDATED
            if held is None:
                return None
            return OUTDATED if self._gone(held) else self._entity(held)
        if shape.owned and key in self.deleted:
            # Its rows went with it, and its view stays readable.
            return self._all_renewed(held)
        if isinstance(held, (CountedRows, ExistingRows, FilteredRows)) and self._part_changed(
            (key, name), shape, held
        ):
            return self._part((key, name), shape, held)
        if isinstance(held, (CountedRows, ExistingRows)):
            return held
        items = cast(tuple[object, ...], held)
        if not shape.owned and self._moved_rows(shape, values[shape_of(cls).key], items):
            return OUTDATED
        kept = tuple(self._entity(item) for item in items if not self._gone(item))
        added = self.added.get((key, name), [])
        unchanged = len(kept) == len(items) and all(
            new is old for new, old in zip(kept, items, strict=True)
        )
        if unchanged and not added:
            return items
        rows = (*kept, *added)
        return _as_held(held, rows)

    def _part_changed(self, owned: tuple[RowId, str], shape: RelationShape, held: _Part) -> bool:
        """Whether a step may have changed what a partial load says about a relation."""
        if not shape.owned:
            return shape.key().owner in self.classes
        if isinstance(held, FilteredRows):
            return owned in self.added or owned in self.updated
        return owned in self.added or owned in self.removed

    def _part(self, owned: tuple[RowId, str], shape: RelationShape, held: _Part) -> object:
        """A count follows the rows a root adds and deletes, and a row that was added exists. In
        every other case only the database knows."""
        added, removed = len(self.added.get(owned, [])), self.removed.get(owned, 0)
        if shape.owned and isinstance(held, CountedRows):
            return CountedRows(held.relation, max(0, len(held) + added - removed))
        if shape.owned and isinstance(held, ExistingRows) and added:
            return ExistingRows(held.relation, True)
        return OUTDATED

    def _gone(self, held: object) -> bool:
        """Whether the step deleted a related row, itself or with the root that owns it."""
        shape, row = shape_of(type(held)), row_id(held)
        gone = row in self.deleted
        if not gone and shape.parent is not None and shape.parent_class is not None:
            root = cast(type[object], shape.parent_class())
            gone = (root, _values(held)[shape.parent]) in self.deleted
        if gone:
            self.replaced.append(held)
        return gone

    def _moved_rows(self, shape: RelationShape, root: object, items: tuple[object, ...]) -> bool:
        """Whether a row the step wrote joined or left a collection ``root`` does not own."""
        column = shape.key()
        held = {row_id(item) for item in items}
        for key, values, names in self.written:
            if key[0] is not column.owner or column.name not in names:
                continue
            value = values[shape_of(key[0]).names.index(column.name)]
            if key in held or value is UNSET or value == root:
                return True
        return False

    def see(self, held: object) -> None:
        """Note ``held``, a related row, as replaced when the step changed what it shows."""
        if not self._gone(held):
            self._entity(held)

    def _entity(self, held: object) -> object:
        """A related row after the step: the same object when nothing changed."""
        if id(held) not in self._after:
            self._after[id(held)] = (held, self._changed(held))
        return self._after[id(held)][1]

    def _changed(self, held: object) -> object:
        state = state_of(held)
        if not isinstance(state, LoadedRow):
            return held
        key = row_id(held)
        row = self.on(key, state)
        return held if row is state and key not in self._touched else self._renewed(held, row)

    def _all_renewed(self, held: object) -> object:
        if not isinstance(held, tuple):
            return held
        items = cast(tuple[object, ...], held)
        return _as_held(items, tuple(self._renewed(item) for item in items))

    def _renewed(self, held: object, row: LoadedRow | None = None) -> object:
        state = state_of(held)
        # What another chain of the running step replaced stays marked: its values are old.
        if not isinstance(state, LoadedRow) or is_moved(held):
            return held
        self.replaced.append(held)
        return instance_of(type(held), self.on(row_id(held), state) if row is None else row)


# --------------------------------------------------------------------------- helpers


def _values(entity: object) -> tuple[object, ...]:
    state = state_of(entity)
    if not isinstance(state, (NewRow, LoadedRow)):
        raise TypeError("a written entity is a new or a loaded row")
    return state.values


def _chainable(snapshot: object) -> LoadedRow:
    cls = type(snapshot)
    if not is_entity_class(cls):
        raise UsageError(
            f"chain(...) takes loaded entities, not {cls.__qualname__}",
            hint="pass other values to the steps as arguments: `c.run(step, order, amount)`",
        )
    row = own_row(snapshot, "chain(...)")
    if isinstance(row, NewRow):
        raise UsageError(
            f"chain(...) got a new {cls.__qualname__}",
            entity=cls,
            hint="insert it, with its owned children, in the step that builds it",
        )
    return row


def _frozen(value: object) -> object:
    """A view as an immutable snapshot of its latest state; anything else as it is."""
    if value is None or not is_entity_class(type(value)):
        return value
    state = state_of(value)
    return instance_of(type(value), state.cell.row) if isinstance(state, ViewRow) else value


def _as_held(held: object, items: tuple[object, ...]) -> tuple[object, ...]:
    """``items`` as the kind of collection ``held`` is: a filtered one stays that."""
    return FilteredRows(items) if isinstance(held, FilteredRows) else items


def _loaded_related(row: LoadedRow) -> Iterator[tuple[object, LoadedRow]]:
    for held in row.relations.values():
        for one in cast(tuple[object, ...], held) if isinstance(held, tuple) else (held,):
            state = state_of(one) if is_entity_class(type(one)) else None
            if isinstance(state, LoadedRow):
                yield one, state


def _collect_related(row: LoadedRow, found: dict[int, object]) -> None:
    """Add every related row that ``row`` holds, those of its related rows included."""
    for held, state in _loaded_related(row):
        if id(held) not in found:
            found[id(held)] = held
            _collect_related(state, found)


class _Copies:
    """Rows with new objects for the related rows they hold: for those in ``passed`` and what
    leads to them, or for all. What is in ``moved`` stays the marked object it is."""

    def __init__(self, moved: Mapping[int, object], passed: set[int] | None = None, /) -> None:
        self._moved = moved
        self._passed = passed
        self._made: dict[int, tuple[object, object]] = {}

    def of(self, row: LoadedRow, /) -> LoadedRow:
        relations = {name: self._held(held) for name, held in row.relations.items()}
        same = all(relations[name] is row.relations[name] for name in relations)
        return row if same else replace(row, relations=relations)

    def _held(self, held: object) -> object:
        if isinstance(held, tuple):
            items = cast(tuple[object, ...], held)
            copies = tuple(self._entity(item) for item in items)
            same = all(new is old for new, old in zip(copies, items, strict=True))
            return items if same else _as_held(items, copies)
        return self._entity(held) if held is not None and is_entity_class(type(held)) else held

    def _entity(self, held: object) -> object:
        if id(held) not in self._made:
            self._made[id(held)] = (held, self._copy(held))
        return self._made[id(held)][1]

    def _copy(self, held: object) -> object:
        state = state_of(held)
        if not isinstance(state, LoadedRow) or id(held) in self._moved:
            return held
        row = self.of(state)
        if self._passed is not None and row is state and id(held) not in self._passed:
            return held
        return instance_of(type(held), row)
