"""``@usecase``: a function that declares what it loads and returns its changes (design 4.5, 4.6).

``pay.bind(order=Order.ref(id))`` describes a run, and ``pay(order, wallet, now=...)`` calls the
function itself, as a test and ``c.run`` do. Both have the function's own signature, so the
checkers see one ``ParamSpec``.
"""

import annotationlib
import functools
import inspect
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final, cast, overload

from platina.core.changes.bound import Bound
from platina.core.changes.changes import Changes, StepResult
from platina.core.changes.invoke import call_step
from platina.core.errors import UsageError
from platina.core.model.functions import plain_function, registry_name
from platina.core.plan.injected import is_injected
from platina.core.plan.options import Isolation, Retry, RunOptions, run_options
from platina.core.schema.types import is_entity_class
from platina.core.snapshot.storage import RefRow, state_of


class Usecase[**P]:
    """What ``@usecase`` returns."""

    __name__: str
    __qualname__: str

    def __init__(self, function: Callable[P, Changes], options: RunOptions, /) -> None:
        functools.update_wrapper(self, function)
        self.__platina_function__: Final = function
        self.__platina_options__: Final = options
        self.__platina_signature__: Final = _signature(function)

    def bind(self, /, *args: P.args, **kwargs: P.kwargs) -> Bound:
        """Describe a run without running it: refs for the rows to load, plain values as they are.
        Pass the result to ``app.run``. A parameter the runner fills is left out."""
        label = f"{self.__qualname__}.bind"
        name = registry_name(self.__platina_function__)
        bound = _bind(label, self.__platina_signature__, args, kwargs)
        injected = _injected(self.__platina_signature__)
        for parameter in injected:
            if parameter in bound.arguments:
                raise UsageError(
                    f"{label}(...) got {parameter}, which the runner fills",
                    usecase=name,
                    hint=f"leave {parameter} out: every attempt gets a fresh value. A test calls "
                    f"`{self.__qualname__}(..., {parameter}=...)` directly",
                )
        bound.apply_defaults()
        given = {one: value for one, value in bound.arguments.items() if one not in injected}
        for parameter, value in given.items():
            if is_injected(value):
                raise UsageError(
                    f"{label}(...) got INJECTED for {parameter}, which the runner does not fill",
                    usecase=name,
                    hint="INJECTED is only the default of a parameter such as `now: Now`",
                )
            _require_refs(label, name, parameter, value)
        return Bound(name, given)

    def __call__(self, /, *args: P.args, **kwargs: P.kwargs) -> StepResult:
        """Call the function on loaded rows, without I/O: in a test on stubs, or by ``c.run``.
        Every parameter is passed, also those the runner would fill."""
        label = self.__qualname__
        bound = _bind(label, self.__platina_signature__, args, kwargs)
        bound.apply_defaults()
        missing = [name for name, value in bound.arguments.items() if is_injected(value)]
        if missing:
            raise UsageError(
                f"{label}(...) was called directly without {', '.join(missing)}",
                usecase=registry_name(self.__platina_function__),
                hint=f"only the runner fills it: pass `{missing[0]}=...` in a direct call",
            )
        return _run(self, bound)

    def __repr__(self) -> str:
        return f"<usecase {self.__qualname__}>"


@overload
def usecase[**P](function: Callable[P, Changes], /) -> Usecase[P]: ...
@overload
def usecase[**P](
    *,
    isolation: Isolation | None = None,
    retry: Retry | None = None,
    timeout: str | None = None,
) -> Callable[[Callable[P, Changes]], Usecase[P]]: ...
def usecase(
    function: Callable[..., Changes] | None = None,
    /,
    *,
    isolation: Isolation | None = None,
    retry: Retry | None = None,
    timeout: str | None = None,
) -> Usecase[...] | Callable[[Callable[..., Changes]], Usecase[...]]:
    """Declare a use case: one ``app.run`` of it is one transaction. An option that is not given
    is the app's default."""
    options = run_options(isolation, retry, timeout)

    def declare(function: Callable[..., Changes]) -> Usecase[...]:
        declared = plain_function(function, "usecase")
        around = function.__qualname__.rpartition(".")[0]
        if around and not around.endswith("<locals>"):
            raise UsageError(
                f"@usecase {function.__qualname__} is a function of a class",
                hint="declare it at module level: a run finds it by its name, and there is no "
                "`self` to call it with",
            )
        return Usecase(declared, options)

    return declare if function is None else declare(function)


def invoke(declared: Usecase[...], arguments: Mapping[str, object], /) -> StepResult:
    """Call the function with a value for every parameter by name (the engine's call)."""
    signature = declared.__platina_signature__
    values = OrderedDict((name, arguments[name]) for name in signature.parameters)
    return _run(declared, inspect.BoundArguments(signature, values))


def _run(declared: Usecase[...], bound: inspect.BoundArguments) -> StepResult:
    function = declared.__platina_function__
    return call_step(
        declared.__qualname__,
        lambda: function(*bound.args, **bound.kwargs),
        usecase=registry_name(function),
    )


def _signature(function: Callable[..., Any]) -> inspect.Signature:
    """The parameters, without evaluating an annotation: one may name a class defined later."""
    signature = inspect.signature(function, annotation_format=annotationlib.Format.STRING)
    for parameter in signature.parameters.values():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            stars = "*" if parameter.kind is parameter.VAR_POSITIONAL else "**"
            raise UsageError(
                f"@usecase {function.__qualname__} takes {stars}{parameter.name}",
                usecase=registry_name(function),
                hint="declare every parameter by name: what a use case loads is fixed at seal",
            )
    return signature


def _bind(
    label: str, signature: inspect.Signature, args: Any, kwargs: Any
) -> inspect.BoundArguments:
    try:
        return signature.bind(*args, **kwargs)
    except TypeError as error:
        raise TypeError(f"{label}(): {error}") from None


def _injected(signature: inspect.Signature) -> tuple[str, ...]:
    return tuple(name for name, one in signature.parameters.items() if is_injected(one.default))


def _require_refs(label: str, usecase: str, parameter: str, value: object) -> None:
    """A run loads its rows itself, so a snapshot read earlier must not be handed in, also not in a
    collection."""
    if isinstance(value, Mapping):
        value = [*cast("Mapping[object, object]", value).values()]
    if isinstance(value, (list, tuple, set, frozenset)):
        for one in cast("Iterable[object]", value):
            _require_refs(label, usecase, parameter, one)
        return
    cls = type(value)
    if is_entity_class(cls) and not isinstance(state_of(value), RefRow):
        raise UsageError(
            f"{label}({parameter}=...) got a {cls.__qualname__} that is not a ref",
            usecase=usecase,
            entity=cls,
            hint=f"pass `{cls.__qualname__}.ref(id)`: the run loads the row in its own transaction",
        )
