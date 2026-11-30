"""Drivers for ``platina.core.snapshot.ids.installed`` (#9 part B2, ADR-0002).

Each returns what ``active_source()`` reported at the points a test asserts on, so the test
modules hold no ``with`` / ``try`` blocks. The ``ContextVar`` is per thread: these run inside the
test's own thread, never in a fixture.
"""

from contextlib import suppress
from uuid import UUID

from platina.core.snapshot.ids import IdSource, active_source, fallback_id, installed
from tools.concurrent_draws import Draw

_VARIANT_RFC = 0b10 << 62


def uuid_with(*, version: int, custom_a: int, sequence: int = 1) -> UUID:
    """An RFC 9562 UUID laid out as the fallback IDs are: ``custom_a`` in the 48 high bits, the
    ``version`` nibble, ``custom_b`` = 0, the RFC variant and ``sequence`` in the low bits."""
    return UUID(int=(custom_a << 80) | (version << 76) | _VARIANT_RFC | sequence)


def fallback_counter() -> Draw:
    """``fallback_id()`` as an ``int`` draw, for ``tools.concurrent_draws.duplicate_draws``."""
    return lambda: fallback_id().int


class Boom(Exception):
    """The exception raised inside ``installed(...)``."""


def source_of(key: UUID) -> IdSource:
    return lambda: key


def active_inside(source: IdSource) -> IdSource | None:
    with installed(source):
        return active_source()


def active_after(source: IdSource) -> IdSource | None:
    with installed(source):
        pass
    return active_source()


def raise_inside(source: IdSource) -> None:
    """Raise ``Boom`` with ``source`` installed; ``installed`` must let it propagate."""
    with installed(source):
        raise Boom


def active_after_raising(source: IdSource) -> IdSource | None:
    with suppress(Boom):
        raise_inside(source)
    return active_source()


def nested_actives(outer: IdSource, inner: IdSource) -> tuple[IdSource | None, IdSource | None]:
    """``(active inside inner, active after inner but inside outer)``."""
    with installed(outer):
        inside = active_inside(inner)
        return inside, active_source()


def active_in_outer_after_inner_raised(outer: IdSource, inner: IdSource) -> IdSource | None:
    with installed(outer):
        active_after_raising(inner)
        return active_source()


def draw_inside(source: IdSource) -> UUID:
    """One draw from the installed source, as entity construction makes it."""
    with installed(source):
        active = active_source()
        if active is None:
            raise AssertionError("installed() left no active source")
        return active()
