"""Move marks: which snapshots a ``chain`` of the current step has replaced (design 10.8).

``with chain(order) as (c, order)`` rebinds the name to a view of the latest state. An alias made
before the block still points at the original, whose values may be stale, so ``chain`` (#13) marks
the originals and every read of a marked snapshot is a ``MovedSnapshotAccess``.

The marks live in a ``ContextVar`` as an immutable mapping, never on the snapshot: a task, thread or
step that is already running and holds the same snapshot is not affected. A task (or, on a
free-threaded build, a thread) *started inside* a step copies its context and keeps the marks; a
step is synchronous and does no I/O, so it has no reason to start one. :func:`step_scope` is installed
around each step's synchronous body (#94); on exit the marks made inside are gone. A nested step
starts with the marks of the step that runs it, so an alias in a closure stays blocked.
"""

import types
from collections.abc import Generator, Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final

# Keyed by ``id()``: equality of an entity reads its values, and a new one may have no hash. The
# value is the snapshot itself, which keeps it alive, so its ``id()`` cannot be reused.
_NOTHING: Final[Mapping[int, object]] = types.MappingProxyType({})
_MOVED: ContextVar[Mapping[int, object] | None] = ContextVar("platina_moved", default=None)


@contextmanager
def step_scope() -> Generator[None]:
    """Keep the move marks made inside the block inside it."""
    token = _MOVED.set(_MOVED.get() or _NOTHING)
    try:
        yield
    finally:
        _MOVED.reset(token)


def in_step() -> bool:
    """Whether a step is running in the current context: only then may anything be moved."""
    return _MOVED.get() is not None


def mark_moved(snapshots: Iterable[object], /) -> None:
    """Mark ``snapshots`` as replaced for the rest of the running step."""
    current = _MOVED.get()
    if current is None:
        raise RuntimeError("mark_moved() needs a running step (step_scope())")
    marks = {id(snapshot): snapshot for snapshot in snapshots}
    _MOVED.set(types.MappingProxyType({**current, **marks}))


def moved_now() -> Mapping[int, object]:
    """The marks of this moment, by ``id()`` of the snapshot; later ones do not change it."""
    return _MOVED.get() or _NOTHING


def is_moved(snapshot: object, /) -> bool:
    """Whether ``snapshot`` (this object) was moved by a ``chain`` of the running step."""
    marks = _MOVED.get()
    return marks is not None and id(snapshot) in marks
