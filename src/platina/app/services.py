"""What ``app.provide`` registers for the ``@process`` handlers (design 4.10, ADR-0021)."""

from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from typing import Any, cast

from platina.core.errors import UsageError
from platina.core.plan.processes import ProcessRecord

type Factory[T] = Callable[[], T | AbstractAsyncContextManager[T]]
"""Makes the object, or an async context manager that gives it and closes it at the end."""

type Services = Mapping[type[Any], object]
"""The object for each class."""


@asynccontextmanager
async def opened(
    factories: Mapping[type[Any], Factory[Any]], processes: Sequence[ProcessRecord], /
) -> AsyncGenerator[Services]:
    """One object of each class that ``processes`` want, until the block ends."""
    wanted: dict[type[Any], tuple[ProcessRecord, str]] = {}
    for record in processes:
        for one in record.parameters:
            if one.wants != "context":
                wanted.setdefault(one.wants, (record, one.name))
    for cls, (record, name) in wanted.items():
        if cls not in factories:
            raise UsageError(
                f"the handler {record.name} wants a {cls.__qualname__} ({name}), and the app was "
                "given none",
                usecase=record.name,
                location=record.location,
                hint=f"`app.provide({cls.__name__}, ...)` before the worker starts, with a function "
                "that makes one",
            )
    async with AsyncExitStack() as stack:
        services: dict[type[Any], object] = {}
        for cls in wanted:
            made: object = factories[cls]()
            if isinstance(made, AbstractAsyncContextManager):
                manager = cast("AbstractAsyncContextManager[object]", made)
                made = await stack.enter_async_context(manager)
            services[cls] = made
        yield services
