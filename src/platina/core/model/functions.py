"""What ``@usecase`` and ``@step`` require of the function they decorate."""

import inspect
from collections.abc import Callable
from typing import Any

from platina.core.errors import UsageError


def plain_function[**P, R](function: Callable[P, R], decorator: str, /) -> Callable[P, R]:
    """``function``, if it is a plain ``def``: no I/O can happen in one that never suspends."""
    if not inspect.isfunction(function):
        raise UsageError(
            f"@{decorator} decorates a function, not {type(function).__qualname__}",
            hint=f"write `@{decorator}` directly above a `def`",
        )
    suspends = inspect.iscoroutinefunction(function) or inspect.isasyncgenfunction(function)
    if suspends or inspect.isgeneratorfunction(function):
        raise UsageError(
            f"@{decorator} {function.__qualname__} is not a plain function",
            hint=f"a {decorator} does no I/O: use `def` without `await` or `yield`",
        )
    return function


def registry_name(function: Callable[..., Any], /) -> str:
    """``shop.billing.usecases.pay``: the module and the qualified name (ADR-0006)."""
    return f"{function.__module__}.{function.__qualname__}"
