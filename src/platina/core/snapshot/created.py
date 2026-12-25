"""The entities a running step constructed, so that one it never inserts is an error (ADR-0010).

:func:`tracking` is installed around a step's synchronous body and hands out the list the
constructor appends to. A nested step has a list of its own: the step that constructs an entity
inserts it. The list is reached through a ``ContextVar``, and ``list.append`` is atomic, so a
thread a step starts on 3.14t (which inherits the context) adds to it safely.
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from platina.core.errors import SourceLocation
from platina.core.snapshot.frames import caller_location


@dataclass(frozen=True, slots=True, eq=False)
class Created:
    """A constructed entity and where."""

    entity: object
    location: SourceLocation | None


_CREATED: ContextVar[list[Created] | None] = ContextVar("platina_created", default=None)


@contextmanager
def tracking() -> Generator[list[Created]]:
    """Collect the entities constructed inside the block."""
    created: list[Created] = []
    token = _CREATED.set(created)
    try:
        yield created
    finally:
        _CREATED.reset(token)


def note_created(entity: object, /) -> None:
    """Remember ``entity``; called by the constructor, whose caller is the line to report."""
    created = _CREATED.get()
    if created is not None:
        created.append(Created(entity, caller_location(2)))
