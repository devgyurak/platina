"""``@step``: a function from snapshots to ``Changes`` that ``chain`` can run (design 4.6)."""

import functools
from collections.abc import Callable
from typing import Final

from platina.core.changes.changes import Changes, StepResult
from platina.core.changes.invoke import call_step
from platina.core.model.functions import plain_function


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
        return call_step(self.__qualname__, lambda: function(*args, **kwargs))

    def __repr__(self) -> str:
        return f"<step {self.__qualname__}>"


def step[**P](function: Callable[P, Changes], /) -> Step[P]:
    """Declare a step: a plain function that returns its changes."""
    return Step(plain_function(function, "step"))
