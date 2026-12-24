"""The entities a running step constructed, so that one it never inserts is an error (ADR-0010).

:func:`tracking` is installed around a step's synchronous body and hands out the list the
constructor appends to. A nested step has a list of its own: the step that constructs an entity
inserts it. The list is reached through a ``ContextVar``, and ``list.append`` is atomic, so a
thread a step starts on 3.14t (which inherits the context) adds to it safely.
"""

import inspect
import re
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from types import FrameType

from platina.core.errors import SourceLocation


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
        created.append(Created(entity, _location()))


def _location() -> SourceLocation | None:
    # this function <- note_created <- Entity.__init__ <- the line that built the entity
    frame = inspect.currentframe()
    for _ in range(3):
        frame = frame.f_back if frame is not None else None
    return None if frame is None else _source_location(frame)


def _source_location(frame: FrameType) -> SourceLocation:
    """The frame's line, its file from the top-level package on (ADR-0006: never absolute)."""
    parts = re.split(r"[\\/]", frame.f_code.co_filename)
    module: object = frame.f_globals.get("__name__")
    depth = module.count(".") + 1 if isinstance(module, str) else 1
    if parts[-1] == "__init__.py":
        depth += 1
    return SourceLocation("/".join(parts[-depth:]), frame.f_lineno, frame.f_code.co_qualname)
