"""Builders for the snapshot states of #11: refs, stubs, views and moved snapshots."""

from collections.abc import Callable
from typing import Any, cast

from platina import Entity
from platina.core.snapshot.moves import mark_moved, step_scope
from platina.core.snapshot.storage import Cell, LoadedRow, ViewRow, instance_of, state_of


def stub(cls: type[Any], **fields: object) -> Any:
    """``cls.stub(**fields)`` with the types erased."""
    return cls.stub(**fields)


def ref_of(cls: type[Any], key: object) -> Any:
    """``cls.ref(key)`` with the types erased: a wrong key, or the ``int`` of an identity key."""
    return cls.ref(key)


def set_relation(state: LoadedRow, name: str, value: object) -> None:
    """Write to the relations of ``state``, which its type does not allow."""
    cast(dict[str, object], state.relations)[name] = value


def loaded_row(entity: object) -> LoadedRow:
    """The state of a loaded entity."""
    return cast(LoadedRow, state_of(entity))


def view_of[E: Entity](entity: E) -> tuple[E, Cell]:
    """A chain view of a loaded ``entity`` and the cell it reads."""
    cell = Cell(loaded_row(entity))
    return instance_of(type(entity), ViewRow(cell)), cell


def in_step_after_moving[T](moved: tuple[object, ...], action: Callable[[], T]) -> T:
    """Run ``action`` in a step in which ``moved`` were handed to a chain."""
    with step_scope():
        mark_moved(moved)
        return action()


def in_nested_step_after_moving[T](moved: tuple[object, ...], action: Callable[[], T]) -> T:
    """The same, with ``action`` in a step that the moving step runs."""
    with step_scope():
        mark_moved(moved)
        with step_scope():
            return action()


def after_a_nested_step_moved[T](moved: tuple[object, ...], action: Callable[[], T]) -> T:
    """Run ``action`` in a step after a step it ran moved ``moved``."""
    with step_scope():
        with step_scope():
            mark_moved(moved)
        return action()


def after_a_failing_step_moved[T](moved: tuple[object, ...], action: Callable[[], T]) -> T:
    """Run ``action`` after a step that moved ``moved`` and raised."""
    try:
        with step_scope():
            mark_moved(moved)
            raise LookupError
    except LookupError:
        return action()
