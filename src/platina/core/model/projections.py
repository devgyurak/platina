"""``@projection``: a read model written from an event (design 4.10, ADR-0018).

The declaration names the event, the read model and the key of the one row that an event writes;
the body is a pure function that returns field operations on that row. Seal checks the rest
(``seal_projections``), once every class is there.
"""

import functools
from collections.abc import Callable, Sequence
from typing import Any, Final, Literal, TypeIs, cast

from platina.core.changes.fold import first_overlap
from platina.core.changes.types import Op
from platina.core.errors import UsageError
from platina.core.model.fields import Column
from platina.core.model.functions import plain_function
from platina.core.model.locations import location_of

type Ops[E] = Sequence[Op[E]]
"""What the body of a projection into ``E`` returns: ``(UserSpending.total.add(x),)``."""

type Mode = Literal["inline", "async"]


class Projection[V, E]:
    """What ``@projection`` returns. Calling it with an event gives the operations, without I/O:
    that is how a test calls it."""

    __name__: str
    __qualname__: str

    def __init__(
        self,
        function: Callable[[V], Ops[E]],
        event: type[V],
        into: type[E],
        key: Column[V, Any] | Callable[[V], object],
        mode: Mode,
        allow_hot_key: str | None,
        /,
    ) -> None:
        functools.update_wrapper(self, function)
        self.__platina_function__: Final = function
        self.__platina_event__: Final = event
        self.__platina_into__: Final = into
        self.__platina_key__: Final = key
        self.__platina_mode__: Final = mode
        self.__platina_hot__: Final = allow_hot_key

    def __call__(self, event: V, /) -> tuple[Op[E], ...]:
        return _checked(self, self.__platina_function__(event))

    def __repr__(self) -> str:
        return f"<projection {self.__qualname__}>"


def projection[V, E](
    *,
    on: type[V],
    into: type[E],
    key: Column[V, Any] | Callable[[V], object],
    mode: Mode = "inline",
    allow_hot_key: str | None = None,
) -> Callable[[Callable[[V], Ops[E]]], Projection[V, E]]:
    """Write the row ``key`` of the read model ``into`` for every ``on`` event, in the
    transaction that emits it. ``key`` is a field of the event that holds an entity's ID; any
    other key makes runs wait for one row, so it needs ``allow_hot_key="the reason"``.
    With ``mode="async"`` the worker (``platina work``, ``app.work()``) writes the row soon after
    the commit, no run waits for it, and any key will do."""

    def declare(function: Callable[[V], Ops[E]], /) -> Projection[V, E]:
        plain = plain_function(function, "projection")
        return Projection(plain, on, into, key, mode, allow_hot_key)

    return declare


def _checked[E](declared: Projection[Any, E], returned: object) -> tuple[Op[E], ...]:
    """The operations a body returned: columns of the target, each once."""
    label, into = declared.__qualname__, declared.__platina_into__
    given = tuple(cast("Sequence[object]", returned)) if isinstance(returned, (tuple, list)) else ()
    ops = tuple(op for op in given if _is_op(op))
    if not isinstance(returned, (tuple, list)) or len(ops) < len(given):
        raise _refused(
            declared,
            f"{label}(...) did not return a tuple of field operations",
            f"`return ({into.__name__}.total.add(event.amount),)`, or `return ()` to write nothing",
        )
    strange = next((op.ref for op in ops if op.ref.owner is not into), None)
    if strange is not None:
        raise _refused(
            declared,
            f"{label}(...) writes {strange.owner.__qualname__}.{strange.name}, and the projection "
            f"is into {into.__qualname__}",
            "a projection writes one row of its target; write another table with a projection of "
            "its own",
        )
    twice = first_overlap(ops)
    if twice is not None:
        raise _refused(
            declared,
            f"{label}(...) writes {into.__qualname__}.{twice.name} twice",
            "write each column once",
        )
    return ops


def _is_op(value: object) -> TypeIs[Op[Any]]:
    return isinstance(value, Op)


def _refused(declared: Projection[Any, Any], message: str, hint: str) -> UsageError:
    return UsageError(
        message,
        entity=declared.__platina_into__,
        location=location_of(declared.__platina_function__),
        hint=hint,
    )
