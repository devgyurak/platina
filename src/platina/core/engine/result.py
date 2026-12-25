"""What a run gives its caller (design 4.5)."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from platina.core.errors import DatabaseError, UsageError
from platina.core.snapshot.shape import SHAPE, RowShape

type CreatedKeys = tuple[tuple[str, tuple[int, ...]], ...]
"""The keys the database made: for each insert, the full name of the entity and its keys."""


@dataclass(frozen=True, slots=True)
class ConsistencyToken:
    """The position of a commit, to read one's own writes: its transaction and the WAL position
    after it. A part that could not be read is ``None``; a query then goes to the primary."""

    xid: str | None
    lsn: str | None


@dataclass(frozen=True, slots=True)
class RunResult:
    """A committed run. ``already_done``: a run with this ID had committed before - an earlier
    call with the same idempotency key, another worker that completed the job, or an attempt of
    this run whose answer was lost - so this one changed nothing, and has no events."""

    run_id: str
    token: ConsistencyToken
    events: Sequence[object] = ()
    already_done: bool = False
    value: object = None
    """What the use case returned with ``Changes.returning(...)``."""
    created_keys: CreatedKeys | None = field(default=(), repr=False)
    """Read it with :meth:`created`; ``None`` when the keys did not arrive."""

    def created(self, cls: type[object], /) -> Sequence[int]:
        """The keys the database made for the new rows of ``cls``, an entity with
        ``pk(generated="identity")``, in no particular order."""
        shape = getattr(cls, "__dict__", {}).get(SHAPE)
        if not isinstance(shape, RowShape) or not shape.identity:
            raise UsageError(
                f"result.created(...) got {getattr(cls, '__qualname__', repr(cls))}, whose keys the database does not make",
                hint="return the ID of a new row with `Changes.returning(order.id)`",
            )
        if self.created_keys is None:
            raise DatabaseError(
                f"the run committed, and the keys of its new {cls.__qualname__} rows are not known",
                sqlstate=None,
                hint="run it with an idempotency key, and call again with the same key",
            )
        name = entity_name(cls)
        return tuple(key for made, keys in self.created_keys if made == name for key in keys)


def entity_name(cls: type[object], /) -> str:
    return f"{cls.__module__}.{cls.__qualname__}"
