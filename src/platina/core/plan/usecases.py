"""``UsecaseRecord``: a use case as the engine runs it (ADR-0012), built by seal."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from platina.core.changes.changes import StepResult
from platina.core.errors import SourceLocation
from platina.core.plan.injected import InjectedKind
from platina.core.plan.options import RunOptions


@dataclass(frozen=True, slots=True)
class ParameterInfo:
    """A parameter: its evaluated annotation, and what the runner fills it with (``None``: the
    caller binds it)."""

    name: str
    annotation: object
    injected: InjectedKind | None


@dataclass(frozen=True, slots=True)
class UsecaseRecord:
    """``name`` is the registry name (``shop.billing.usecases.pay``, ADR-0006). ``invoke`` runs
    the function on a value for every parameter, without I/O. The load plan joins with #14."""

    name: str
    location: SourceLocation | None
    options: RunOptions
    parameters: tuple[ParameterInfo, ...]
    invoke: Callable[[Mapping[str, object]], StepResult]
