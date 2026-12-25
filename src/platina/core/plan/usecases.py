"""``UsecaseRecord``: a use case as the engine runs it (ADR-0012), built by seal."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from platina.core.changes.changes import StepResult
from platina.core.errors import SourceLocation
from platina.core.plan.injected import InjectedKind
from platina.core.plan.load_plan import LoadPlan
from platina.core.plan.options import RunOptions


@dataclass(frozen=True, slots=True)
class ParameterInfo:
    """A parameter: its evaluated annotation, and what the runner fills it with: an injected
    value, the rows of a dependent load (``"load"``), or nothing (``None``: the caller binds
    it)."""

    name: str
    annotation: object
    injected: InjectedKind | Literal["load"] | None


@dataclass(frozen=True, slots=True)
class UsecaseRecord:
    """``name`` is the registry name (``shop.billing.usecases.pay``, ADR-0006). ``invoke`` runs
    the function on a value for every parameter, without I/O. ``loads`` has the stages that load
    its rows. ``defaults`` has those of the parameters a caller binds, and ``classes`` the entities,
    enums and classes of objects that the annotations name, by module and name: what is needed to
    read stored arguments."""

    name: str
    location: SourceLocation | None
    options: RunOptions
    parameters: tuple[ParameterInfo, ...]
    loads: LoadPlan
    invoke: Callable[[Mapping[str, object]], StepResult]
    defaults: Mapping[str, object]
    classes: Mapping[str, type[object]]
