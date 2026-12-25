"""Seal: the modules of an app, imported and checked, as one immutable object (ADR-0001, ADR-0014)."""

import importlib
import pkgutil
import types
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from platina.core.errors import PlatinaError, SealError
from platina.core.model.registry import Registry, collect
from platina.core.model.seal import seal_entities
from platina.core.model.seal_processes import seal_processes
from platina.core.model.seal_projections import seal_projections
from platina.core.model.seal_queries import seal_queries
from platina.core.model.seal_usecases import seal_usecases
from platina.core.plan.processes import ProcessRecord
from platina.core.plan.projections import SealedProjections
from platina.core.plan.usecases import UsecaseRecord
from platina.core.schema.entities import EntityMap


@dataclass(frozen=True, slots=True)
class SealedRegistry:
    """What the app consists of, checked: its declarations, the entities as the compiler reads
    them, the use cases by registry name, the projections and the handlers, as they are run."""

    registry: Registry
    entities: EntityMap
    usecases: Mapping[str, UsecaseRecord]
    projections: SealedProjections
    processes: tuple[ProcessRecord, ...]


def seal_modules(
    names: Sequence[str], imports: Callable[[str], None] = lambda _: None, /
) -> SealedRegistry:
    """Import the modules and check what they declare. A package stands for itself and every
    module under it, in the order of their names. ``imports`` is told each name first."""

    def imported(name: str, listed: str) -> types.ModuleType:
        imports(name)
        return _imported(name, listed=listed)

    modules: dict[str, types.ModuleType] = {}
    for name in names:
        for module in _with_submodules(imported(name, name), name, imported):
            modules.setdefault(module.__name__, module)
    registry = collect(modules.values())
    entities = seal_entities(registry)
    seal_queries(registry)
    return SealedRegistry(
        registry,
        entities,
        seal_usecases(registry, entities),
        seal_projections(registry, entities),
        seal_processes(registry),
    )


def _with_submodules(
    module: types.ModuleType, listed: str, imported: Callable[[str, str], types.ModuleType]
) -> Iterator[types.ModuleType]:
    yield module
    path = getattr(module, "__path__", None)
    if path is None:
        return
    for found in sorted(pkgutil.iter_modules(path), key=lambda one: one.name):
        if found.name != "__main__":  # importing it runs the program
            name = f"{module.__name__}.{found.name}"
            yield from _with_submodules(imported(name, listed), listed, imported)


def _imported(name: str, *, listed: str) -> types.ModuleType:
    try:
        return importlib.import_module(name)
    except PlatinaError:
        raise  # a declaration was refused, and says where
    except (Exception, SystemExit) as error:
        missing = isinstance(error, ModuleNotFoundError) and error.name == name
        raise SealError(
            f"the module {name} cannot be imported: {type(error).__name__}: {error}",
            details=(("Listed", f"App(modules=[{listed!r}, ...])"),),
            hint="write the module's dotted name as an import would"
            if missing
            else "the module itself fails: import it on its own to see where"
            if name == listed
            else f"a package stands for every module under it: if {name} is no part of the "
            f"app, list the modules of {listed} one by one",
        ) from error
