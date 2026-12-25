"""What a use case declared to load, for the error of a relation it did not (design 4.13)."""

from collections.abc import Generator, Iterator, Sequence
from contextlib import contextmanager

from platina.core.errors import RelationNotLoaded
from platina.core.plan.load_plan import ParameterLoad, RecursiveLoad, RelationLoad, WhenLoad
from platina.core.plan.usecases import UsecaseRecord


@contextmanager
def declarations_shown(record: UsecaseRecord, /) -> Generator[None]:
    """Give a ``RelationNotLoaded`` raised inside what ``record`` declared: by the use case, or by
    the function of a ``Load.after``."""
    try:
        yield
    except RelationNotLoaded as error:
        raise _with_declarations(error, record).with_traceback(
            error.__traceback__
        ) from error.__cause__


def _with_declarations(error: RelationNotLoaded, record: UsecaseRecord) -> RelationNotLoaded:
    """``error`` with the use case and what its parameters load for the entity that was read."""
    declared = tuple(
        ("Actual load declaration", _written(load))
        for stage in record.loads.stages
        for load in stage
        if error.entity in _entities(load)
    )
    (message,) = error.args
    return RelationNotLoaded(
        message,
        usecase=error.usecase or record.name,
        entity=error.entity,
        field=error.field,
        location=error.location,
        hint=error.hint,
        details=(*error.details, *declared),
    )


def _paths(load: ParameterLoad) -> tuple[RelationLoad, ...]:
    return () if isinstance(load, (WhenLoad, RecursiveLoad)) else load.paths


def _entities(load: ParameterLoad) -> set[type[object]]:
    """The classes whose rows the parameter holds."""
    return {load.entity, *_targets(_paths(load))}


def _targets(loads: Sequence[RelationLoad]) -> Iterator[type[object]]:
    for load in loads:
        yield load.info.target
        yield from _targets(load.children)


def _written(load: ParameterLoad) -> str:
    """``order: Load(Order.items.load(Item.product))``; ``order: Order`` when it is the row
    alone."""
    paths = ", ".join(map(_path, _paths(load)))
    return f"{load.parameter}: " + (f"Load({paths})" if paths else load.entity.__qualname__)


def _path(load: RelationLoad) -> str:
    path = f"{load.relation.owner.__qualname__}.{load.relation.name}"
    if load.where is not None:
        path += ".where(...)"
    if load.amount != "rows":
        path += f".{load.amount}()"
    if load.children:
        path += f".load({', '.join(map(_path, load.children))})"
    return path
