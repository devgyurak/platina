"""The registry: the declarations an app consists of, as an explicit immutable object (ADR-0014).

A declaration registers nothing. At seal, ``app`` (#21) imports the modules of
``App(modules=[...])`` and calls :func:`collect`; tests build one from classes with
:meth:`Registry.of`. Seal's pure checks take the registry as an argument
(``platina.core.model.seal``). Nothing here imports a module: ``collect`` reads the namespaces of
modules it is given, and a lazy-import object in one is not a class, so it is skipped without
being reified (ADR-0014, Context).
"""

import types
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal, cast

from platina.core.errors import UsageError
from platina.core.model.annotations import is_entity
from platina.core.model.dto import is_dto
from platina.core.model.processes import Process
from platina.core.model.projections import Projection
from platina.core.model.repository import Repository
from platina.core.model.usecases import Usecase
from platina.core.schema.types import is_event_class, is_value_class

type _Kind = Literal[
    "entity", "value", "event", "use case", "projection", "process", "repository", "dto"
]

_ARTICLE: dict[_Kind, str] = {
    "entity": "an entity class",
    "value": "a @value class",
    "event": "an @event class",
    "use case": "a @usecase",
    "projection": "a @projection",
    "process": "an @process handler",
    "repository": "a Repository class",
    "dto": "a @dto class",
}
type _Declaration = type | Usecase[...] | Projection[Any, Any] | Process[Any, ...]

_PLURAL: dict[_Kind, str] = {
    "entity": "entity classes",
    "value": "value classes",
    "event": "event classes",
    "use case": "use cases",
    "projection": "projections",
    "process": "@process handlers",
    "repository": "repositories",
    "dto": "@dto classes",
}


@dataclass(frozen=True, slots=True)
class Registry:
    """Entities, ``@value``, ``@event`` and ``@dto`` classes, use cases, Repository classes,
    projections and ``@process`` handlers, each in collection order, no duplicates. A repository is its class: an instance holds nothing."""

    entities: tuple[type, ...] = ()
    values: tuple[type, ...] = ()
    events: tuple[type, ...] = ()
    usecases: tuple[Usecase[...], ...] = ()
    repositories: tuple[type, ...] = ()
    projections: tuple[Projection[Any, Any], ...] = ()
    processes: tuple[Process[Any, ...], ...] = ()
    dtos: tuple[type, ...] = ()

    def __post_init__(self) -> None:
        slots: tuple[tuple[_Kind, tuple[object, ...]], ...] = (
            ("entity", self.entities),
            ("value", self.values),
            ("event", self.events),
            ("use case", self.usecases),
            ("repository", self.repositories),
            ("projection", self.projections),
            ("process", self.processes),
            ("dto", self.dtos),
        )
        for kind, items in slots:
            for item in items:
                if _kind(item) != kind:
                    raise UsageError(
                        f"{_label(item)} is not {_ARTICLE[kind]}, so it is not one of the "
                        f"registry's {_PLURAL[kind]}",
                        hint="build a registry with Registry.of(...) or collect(modules)",
                    )
            if len(set(items)) != len(items):
                raise UsageError(
                    f"a registry lists one of its {_PLURAL[kind]} twice",
                    hint="build a registry with Registry.of(...) or collect(modules)",
                )

    @classmethod
    def of(cls, *declarations: _Declaration) -> Registry:
        """A registry of ``declarations``; one given twice is kept once. A nested or
        function-local one is accepted here, though :func:`collect` never finds one (ADR-0014)."""
        for item in declarations:
            if _kind(item) is None:
                raise UsageError(
                    f"{_label(item)} is not a declaration: a registry holds Entity subclasses, "
                    "@value, @event and @dto classes, use cases, projections, @process handlers and "
                    "Repository classes",
                    hint="pass the classes and the decorated functions of the app",
                )
        return _registry(dict.fromkeys(declarations))


def collect(modules: Iterable[types.ModuleType], /) -> Registry:
    """The declarations each module defines, in module order then definition order: a class or
    use case in the module's namespace whose ``__module__`` is the module and whose
    ``__qualname__`` has no ``.`` (not nested, not built in a function). Re-exported ones,
    lazy-import objects and other values are skipped; one bound twice, or a module given twice, is
    collected once."""
    found: dict[_Declaration, None] = {}
    for module in modules:
        for item in vars(module).values():
            if (
                isinstance(item, (type, Usecase, Projection, Process))
                and _kind(cast("object", item)) is not None
                and item.__module__ == module.__name__
                and "." not in item.__qualname__
            ):
                found[item] = None
    return _registry(found)


def _registry(found: Iterable[_Declaration]) -> Registry:
    classes = [item for item in found if isinstance(item, type)]
    return Registry(
        entities=tuple(item for item in classes if _kind(item) == "entity"),
        values=tuple(item for item in classes if _kind(item) == "value"),
        events=tuple(item for item in classes if _kind(item) == "event"),
        usecases=tuple(item for item in found if isinstance(item, Usecase)),
        repositories=tuple(item for item in classes if _kind(item) == "repository"),
        projections=tuple(item for item in found if isinstance(item, Projection)),
        processes=tuple(item for item in found if isinstance(item, Process)),
        dtos=tuple(item for item in classes if _kind(item) == "dto"),
    )


def _kind(item: object) -> _Kind | None:
    if isinstance(item, Usecase):
        return "use case"
    if isinstance(item, Projection):
        return "projection"
    if isinstance(item, Process):
        return "process"
    if not isinstance(item, type):
        return None
    cls: type[object] = item
    if is_entity(cls):
        return "entity"
    if is_value_class(cls):
        return "value"
    if is_event_class(cls):
        return "event"
    if is_dto(cls):
        return "dto"
    if issubclass(cls, Repository) and cls is not Repository:
        return "repository"
    return None


def _label(item: object) -> str:
    return item.__qualname__ if isinstance(item, type) else repr(item)
