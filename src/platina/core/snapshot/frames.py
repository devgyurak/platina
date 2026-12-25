"""The line of user code that called into the core, for ``Location:`` (ADR-0006)."""

import inspect
import re
from types import FrameType

from platina.core.errors import SourceLocation


def caller_location(depth: int = 1, /) -> SourceLocation | None:
    """The line that called the function calling this one; ``depth`` counts the calls between."""
    frame = inspect.currentframe()
    for _ in range(depth + 1):
        frame = frame.f_back if frame is not None else None
    return None if frame is None else _source_location(frame)


def _source_location(frame: FrameType) -> SourceLocation:
    """The frame's line, its file from the top-level package on (never absolute)."""
    parts = re.split(r"[\\/]", frame.f_code.co_filename)
    module: object = frame.f_globals.get("__name__")
    depth = module.count(".") + 1 if isinstance(module, str) else 1
    if parts[-1] == "__init__.py":
        depth += 1
    return SourceLocation("/".join(parts[-depth:]), frame.f_lineno, frame.f_code.co_qualname)
