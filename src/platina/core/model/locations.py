"""Where a function is defined, for the ``Location:`` line of an error (ADR-0006)."""

import types
from collections.abc import Callable

from platina.core.errors import SourceLocation


def location_of(fn: Callable[..., object], /) -> SourceLocation | None:
    """Where ``fn`` is defined (ADR-0006): the path from the top-level package
    (``shop/billing/models.py``), the bare file name when it cannot be derived, or a pseudo name
    (``<string>``) as it is; the first line; the qualified name."""
    code = getattr(fn, "__code__", None)
    if not isinstance(code, types.CodeType):
        return None
    filename = code.co_filename.replace("\\", "/")
    module = getattr(fn, "__module__", None)
    module_path = module.replace(".", "/") if isinstance(module, str) else None
    file = filename.rsplit("/", 1)[-1]
    if filename.startswith("<"):
        file = filename
    elif module_path is not None:
        for suffix in (f"{module_path}.py", f"{module_path}/__init__.py"):
            if filename == suffix or filename.endswith("/" + suffix):
                file = suffix
    qualname = getattr(fn, "__qualname__", None)
    return SourceLocation(
        file, code.co_firstlineno, qualname if isinstance(qualname, str) else None
    )
