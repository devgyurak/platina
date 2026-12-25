"""``Changes`` and ``StepResult``: what a step returns and what calling it gives (design 4.4, 4.6).

A ``Changes`` is data: building one writes nothing, and one that is not returned has no effect.
``+`` collects the changes of **one** step, whose reads all saw the same snapshots; two steps are
connected with ``chain``, so a ``StepResult`` has no ``+``.
"""

from collections.abc import Sequence
from typing import Final

from platina.core.changes.assertions import Updated, inserted, removed, updated, written
from platina.core.changes.bound import Bound
from platina.core.changes.join import joined
from platina.core.changes.record import Record, Returned


class Changes:
    """The changes of one step. ``Changes()`` changes nothing: the start of a loop that adds."""

    __slots__ = ("__platina_record__",)

    __platina_record__: Record

    def __init__(self) -> None:
        object.__setattr__(self, "__platina_record__", Record())

    def __add__(self, other: Changes, /) -> Changes:
        """Both changes; a ``ConflictingWrites`` when they write one field, or one row in ways
        that do not combine."""
        if not isinstance(other, Changes):  # pyright: ignore[reportUnnecessaryIsInstance]
            return NotImplemented
        return changes_of(joined(record_of(self), record_of(other)))

    def returning(self, value: object, /) -> Changes:
        """These changes, and ``value`` for whoever runs the use case (``result.value``), such as
        the ID of a new row. Once in a step."""
        return changes_of(joined(record_of(self), Record(value=Returned(value))))

    def __setattr__(self, name: str, value: object, /) -> None:
        raise AttributeError(f"Changes is immutable; {name} was not set")

    def __repr__(self) -> str:
        record = record_of(self)
        return f"<Changes: {_counted(record)}>"


class StepResult:
    """What a direct call of a use case or step gives: its changes, for a test to look at or for
    ``c.run``. It has no ``+``: a second step has to see the first one's changes (``chain``)."""

    __slots__ = ("__platina_record__",)

    def __init__(self, changes: Changes, /) -> None:
        self.__platina_record__: Final = record_of(changes)

    def updated[E](self, row: E, /) -> Updated[E]:
        """What the step wrote to a row it was given, or to a child of one:
        ``r.updated(order)[Order.status] == PAID``. It is false when that is nothing."""
        return updated(self.__platina_record__, row)

    def inserted[E](self, entity: type[E], /) -> list[E]:
        """The new rows of ``entity``, in the order they were inserted. A column the database
        fills in, such as ``version``, has no value."""
        return inserted(self.__platina_record__, entity)

    def removed(self, row: object, /) -> bool:
        """Whether the step deletes ``row``: by itself, or with the root that owns it."""
        return removed(self.__platina_record__, row)

    @property
    def written(self) -> list[object]:
        """Every row the step inserts, updates or deletes, a root before its children: to say that
        there is no other."""
        return written(self.__platina_record__)

    @property
    def events(self) -> Sequence[object]:
        """The events, in the order they were emitted: a new list, to compare with one."""
        return list(self.__platina_record__.events)

    @property
    def then(self) -> Sequence[Bound]:
        """The use cases to run after the commit, in the order of ``then(...)``: a new list, to
        compare with ``[issue_receipt.bind(...)]``."""
        return list(self.__platina_record__.after)

    @property
    def value(self) -> object:
        """What the step returned with ``Changes.returning(...)``; ``None`` without one."""
        returned = self.__platina_record__.value
        return None if returned is None else returned.value

    def __repr__(self) -> str:
        record = self.__platina_record__
        return f"<StepResult: {_counted(record)}>"


def _counted(record: Record) -> str:
    after = f", {len(record.after)} use case(s) after it" if record.after else ""
    return f"{len(record.writes)} row(s), {len(record.events)} event(s){after}"


def changes_of(record: Record, /) -> Changes:
    """The core's constructor of a ``Changes`` from its record."""
    changes = Changes()
    object.__setattr__(changes, "__platina_record__", record)
    return changes


def record_of(changes: Changes | StepResult, /) -> Record:
    """The writes and events behind ``changes``."""
    return changes.__platina_record__
