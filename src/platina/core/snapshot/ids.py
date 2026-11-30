"""The ID source of new entities: the read side of ADR-0002 (#9 decision, 2026-11-30).

``Order(...)`` takes a ``uuid7`` key from the source active in the current context. The engine
(#17) installs the runner's real source around each attempt, and the direct-call wrapper of
``@usecase`` / ``@step`` (#12) installs the fallback when none is active. Outside any of them
building an entity is a ``UsageError`` (ADR-0002 Decision 4). The core never calls a UUID or
clock function itself (A106).

The fallback sequence is the one process-wide counter the architecture rule allows: an
``itertools.count()`` used only through ``__next__``. Its IDs are RFC 9562 version-8 UUIDs:
``custom_a`` is the 48-bit marker ``0x706C6174696E`` ("platin"), ``custom_b`` is 0, and
``custom_c`` (the 62 low bits) is the sequence number. Real IDs are version 7, so the two spaces
never overlap, and #15's planner rejects a fallback ID before it reaches a commit.

A source is installed only around a synchronous call (the use case's invocation), never across a
``yield``: the engine is a generator, and a ``ContextVar`` token set before a ``yield`` cannot be
reset from the context that resumes it (#17).

On free-threaded 3.14t a new thread starts with a copy of its parent's context
(``sys.flags.thread_inherit_context`` is 1, 0 on the GIL build; measured on 3.14.7), so a source
installed before a thread starts is also active in that thread on 3.14t, and not on the GIL
build. Tests install a source inside the test body.
"""

import itertools
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import UUID

type IdSource = Callable[[], UUID]

_ACTIVE: ContextVar[IdSource | None] = ContextVar("platina_id_source", default=None)
_SEQUENCE = itertools.count(1)

FALLBACK_MARKER = 0x706C6174696E
_VERSION_8 = 0x8 << 76
_VARIANT_RFC = 0b10 << 62
_SEQUENCE_BITS = (1 << 62) - 1


def fallback_id() -> UUID:
    """The next ID of the process-wide fallback sequence (tests, direct calls, stubs)."""
    sequence = next(_SEQUENCE) & _SEQUENCE_BITS
    return UUID(int=(FALLBACK_MARKER << 80) | _VERSION_8 | _VARIANT_RFC | sequence)


def is_fallback_id(value: UUID, /) -> bool:
    """Whether ``value`` comes from the fallback sequence, not from a real source."""
    return value.version == 8 and value.int >> 80 == FALLBACK_MARKER


def active_source() -> IdSource | None:
    """The source installed in the current context, if any."""
    return _ACTIVE.get()


@contextmanager
def installed(source: IdSource, /) -> Generator[None]:
    """Make ``source`` the active one inside the block; the outer one is restored on any exit."""
    token = _ACTIVE.set(source)
    try:
        yield
    finally:
        _ACTIVE.reset(token)
