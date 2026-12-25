"""``@process``: a handler that talks to the world outside after an event (design 3.5, 4.10,
ADR-0021).

It is the only declaration of an app that may do I/O, so it is an ``async def``. It gets the event, and
objects that ``app.provide`` makes; it returns the description of one use case, or ``None``. It
never runs one: the worker commits it together with the record that the job is done.
"""

import functools
import inspect
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, Concatenate, Final, Protocol, cast, overload

from platina.core.changes.bound import Bound
from platina.core.errors import UsageError
from platina.core.plan.options import duration
from platina.core.plan.retrying import HANDLER, RetryLater

type Handling[E, **P] = Callable[Concatenate[E, P], Awaitable[Bound | None]]
"""A handler of the event ``E``: the event is its first parameter."""


class Process[E, **P]:
    """What ``@process`` returns. Calling it calls the handler, as a test does with an event, a
    ``ProcessContext`` and fakes for the services."""

    __name__: str
    __qualname__: str

    def __init__(
        self,
        function: Handling[E, P],
        events: tuple[type[object], ...],
        timeout: timedelta,
        retry: RetryLater,
        /,
    ) -> None:
        functools.update_wrapper(self, function)
        self.__platina_function__: Final = function
        self.__platina_events__: Final = events
        self.__platina_timeout__: Final = timeout
        self.__platina_retry__: Final = retry

    def __call__(self, event: E, /, *args: P.args, **kwargs: P.kwargs) -> Awaitable[Bound | None]:
        return self.__platina_function__(event, *args, **kwargs)

    def __repr__(self) -> str:
        return f"<process {self.__qualname__}>"


class _Declare[E](Protocol):
    def __call__[**P](self, function: Handling[E, P], /) -> Process[E, P]: ...


@overload
def process[E](
    *, on: type[E], timeout: str = "30s", retry: RetryLater = HANDLER
) -> _Declare[E]: ...
@overload
def process[A, B](
    *, on: tuple[type[A], type[B]], timeout: str = "30s", retry: RetryLater = HANDLER
) -> _Declare[A | B]: ...
@overload
def process[A, B, C](
    *, on: tuple[type[A], type[B], type[C]], timeout: str = "30s", retry: RetryLater = HANDLER
) -> _Declare[A | B | C]: ...
@overload
def process[A, B, C, D](
    *,
    on: tuple[type[A], type[B], type[C], type[D]],
    timeout: str = "30s",
    retry: RetryLater = HANDLER,
) -> _Declare[A | B | C | D]: ...
def process(
    *,
    on: type[Any] | tuple[type[Any], ...],
    timeout: str = "30s",
    retry: RetryLater = HANDLER,
) -> _Declare[Any]:
    """Call the decorated ``async def`` for every ``on`` event, once its run has committed::

        @process(on=PaymentRequested)
        async def approve(e: PaymentRequested, ctx: ProcessContext, pg: PgClient) -> Bound | None:
            res = await pg.approve(e.payment_key, idempotency_key=ctx.idempotency_key)
            return confirm.bind(order=Order.ref(e.order_id)) if res.ok else None

    The events of one aggregate come one after the other, in their order; ``on=(A, B)`` keeps two
    types of events in one order. The handler may be called again for an event, after a failure or
    when a worker died, so every call to a service carries ``ctx.idempotency_key``. A call
    ends after ``timeout``; what it raises is tried again within ``retry``."""
    events = cast("tuple[object, ...]", on if isinstance(on, tuple) else (on,))
    lasts = duration(timeout)
    if not isinstance(retry, RetryLater):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise UsageError(
            f"@process(retry={retry!r}) is not a RetryLater",
            hint="`retry=RetryLater(max_attempts=15, within='24h')`",
        )

    def declare(function: Handling[Any, ...], /) -> Process[Any, ...]:
        if not inspect.iscoroutinefunction(function):
            name = getattr(function, "__qualname__", type(function).__qualname__)
            raise UsageError(
                f"@process {name} is not an async function",
                hint="write `async def`; a client without async goes in "
                "`await anyio.to_thread.run_sync(...)`",
            )
        return Process(function, cast("tuple[type[object], ...]", events), lasts, retry)

    return cast("_Declare[Any]", declare)
