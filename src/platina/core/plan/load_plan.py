"""The sealed load plan: what each stage loads, fixed before anything runs (design 4.7, 10.5).

Stage 1 has every row the caller names and the loads that fold into it. A ``Load.after`` is one
stage after the latest one its arguments come from, so the number of stages is the depth of the
declarations and never depends on data.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from platina.core.expr.nodes import Node
from platina.core.expr.refs import ColumnRef, RelationRef
from platina.core.plan.paths import Amount
from platina.core.schema.entities import RelationInfo


@dataclass(frozen=True, slots=True)
class RelationLoad:
    """A relation loaded with its row, in the row's stage."""

    relation: RelationRef
    info: RelationInfo
    amount: Amount
    where: Node | None
    children: tuple[RelationLoad, ...]


@dataclass(frozen=True, slots=True)
class RootLoad:
    """The row of the ref the caller binds. ``optional``: the caller may bind ``None``."""

    parameter: str
    entity: type[object]
    optional: bool
    paths: tuple[RelationLoad, ...]


@dataclass(frozen=True, slots=True)
class WhenLoad:
    """``Load.when``: the row whose ``column`` equals ``equals`` of the row of the parameter
    ``source``, if ``condition`` holds for that row."""

    parameter: str
    entity: type[object]
    source: str
    condition: Node
    column: ColumnRef
    equals: ColumnRef
    missing_ok: bool


@dataclass(frozen=True, slots=True)
class AfterLoad:
    """``Load.after``: the rows of the refs, or of the row set, that ``function`` returns for the
    values of ``arguments``. ``many``: a list, whose order and duplicates the result keeps;
    ``row_set``: the rows that match, by key, perhaps none."""

    parameter: str
    entity: type[object]
    many: bool
    row_set: bool
    function: Callable[..., object]
    arguments: tuple[str, ...]
    optional: bool
    """The function may return ``None``."""
    missing_ok: bool
    paths: tuple[RelationLoad, ...]


@dataclass(frozen=True, slots=True)
class RecursiveLoad:
    """``Load.recursive``, from the row of the parameter ``source``. A row more than
    ``max_depth`` steps away is an error."""

    parameter: str
    entity: type[object]
    source: str
    start: RelationLoad
    via: RelationLoad
    max_depth: int


type ParameterLoad = RootLoad | WhenLoad | AfterLoad | RecursiveLoad


@dataclass(frozen=True, slots=True)
class LoadPlan:
    """The loads of each stage, in parameter order. There is always a stage 1: it begins the
    transaction, also for a use case that loads nothing."""

    stages: tuple[tuple[ParameterLoad, ...], ...]


class DependencyCycle(Exception):
    """Dependent loads that wait for each other; ``names`` is the cycle. Internal: seal reports
    it."""

    def __init__(self, names: tuple[str, ...], /) -> None:
        super().__init__(names)
        self.names = names


def stage_numbers(
    folded: Mapping[str, str | None], after: Mapping[str, Sequence[str]], /
) -> dict[str, int]:
    """The stage of every load. ``folded`` maps a load to the one whose stage it shares (``None``:
    a row the caller names, stage 1); ``after`` maps a ``Load.after`` to its arguments, of which
    those that are no load count as stage 1."""
    stages: dict[str, int] = {}

    def stage(name: str, waiting: tuple[str, ...]) -> int:
        if name in waiting:
            raise DependencyCycle((*waiting[waiting.index(name) :], name))
        if name not in stages:
            here = (*waiting, name)
            if name in after:
                stages[name] = 1 + max((stage(one, here) for one in after[name]), default=1)
            else:
                source = folded.get(name)
                stages[name] = 1 if source is None else stage(source, here)
        return stages[name]

    return {name: stage(name, ()) for name in (*folded, *after)}
