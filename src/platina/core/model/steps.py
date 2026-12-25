"""``@step``: a function from snapshots to ``Changes`` that ``chain`` can run (design 4.6)."""

import functools
import inspect
from collections.abc import Callable
from typing import Final

from platina.core.changes.changes import Changes, StepResult
from platina.core.changes.invoke import call_step
from platina.core.errors import UsageError


class Step[**P]:
    """What ``@step`` returns. Calling it runs the function, without I/O, and gives its changes as
    a ``StepResult``: run it with ``c.run`` in a chain, or directly in a test."""

    __name__: str
    __qualname__: str

    def __init__(self, function: Callable[P, Changes], /) -> None:
        functools.update_wrapper(self, function)
        self.__platina_function__: Final = function

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> StepResult:
        function = self.__platina_function__
        return call_step(_name(function), lambda: function(*args, **kwargs))

    def __repr__(self) -> str:
        return f"<step {_name(self.__platina_function__)}>"


def step[**P](function: Callable[P, Changes], /) -> Step[P]:
    """Declare a step: a plain function that returns its changes."""
    if not inspect.isfunction(function):
        raise UsageError(
            f"@step decorates a function, not {type(function).__qualname__}",
            hint="write `@step` directly above a `def`",
        )
    suspends = inspect.iscoroutinefunction(function) or inspect.isasyncgenfunction(function)
    if suspends or inspect.isgeneratorfunction(function):
        raise UsageError(
            f"@step {function.__qualname__} is not a plain function",
            hint="a step does no I/O: use `def` without `await` or `yield`",
        )
    return Step(function)


def _name(function: Callable[..., object]) -> str:
    return getattr(function, "__qualname__", type(function).__qualname__)
