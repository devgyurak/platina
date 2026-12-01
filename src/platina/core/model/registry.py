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
from typing import Literal

from platina.core.errors import UsageError
from platina.core.model.event import EVENT_MARKER
from platina.core.schema.types import ENTITY_MARKER, is_entity_class, is_value_class

type _Kind = Literal["entity", "value", "event"]

_ARTICLE: dict[_Kind, str] = {"entity": "an entity", "value": "a @value", "event": "an @event"}


@dataclass(frozen=True, slots=True)
class Registry:
    """Entities, ``@value`` and ``@event`` classes, each in collection order, no duplicates. Use
    cases and Repositories join when their issues add them (#94)."""

    entities: tuple[type, ...] = ()
    values: tuple[type, ...] = ()
    events: tuple[type, ...] = ()

    def __post_init__(self) -> None:
        slots: tuple[tuple[_Kind, tuple[type, ...]], ...] = (
            ("entity", self.entities),
            ("value", self.values),
            ("event", self.events),
        )
        for kind, items in slots:
            for item in items:
                if _kind(item) != kind:
                    raise UsageError(
                        f"{_label(item)} is not {_ARTICLE[kind]} class, so it is not one of the "
                        f"registry's {kind} classes",
                        hint="build a registry with Registry.of(...) or collect(modules)",
                    )
            if len(set(items)) != len(items):
                raise UsageError(
                    f"a registry lists one of its {kind} classes twice",
                    hint="build a registry with Registry.of(...) or collect(modules)",
                )

    @classmethod
    def of(cls, *classes: type) -> Registry:
        """A registry of ``classes``; one given twice is kept once. A nested or function-local
        class is accepted here, though :func:`collect` never finds one (ADR-0014)."""
        for item in classes:
            if _kind(item) is None:
                raise UsageError(
                    f"{_label(item)} is not a declaration: a registry holds Entity subclasses, "
                    "@value and @event classes",
                    hint="pass the entity, value and event classes of the app",
                )
        return _registry(dict.fromkeys(classes))


def collect(modules: Iterable[types.ModuleType], /) -> Registry:
    """The declarations each module defines, in module order then definition order: a class in
    the module's namespace whose ``__module__`` is the module and whose ``__qualname__`` has no
    ``.`` (not nested, not built in a function). Re-exported classes, lazy-import objects and
    other values are skipped; a class bound twice, or a module given twice, is collected once."""
    found: dict[type, None] = {}
    for module in modules:
        for item in vars(module).values():
            if (
                isinstance(item, type)
                and _kind(item) is not None
                and item.__module__ == module.__name__
                and "." not in item.__qualname__
            ):
                found[item] = None
    return _registry(found)


def _registry(classes: dict[type, None]) -> Registry:
    return Registry(
        entities=tuple(item for item in classes if _kind(item) == "entity"),
        values=tuple(item for item in classes if _kind(item) == "value"),
        events=tuple(item for item in classes if _kind(item) == "event"),
    )


def _kind(item: object) -> _Kind | None:
    if not isinstance(item, type):
        return None
    cls: type[object] = item
    if is_entity_class(cls) and ENTITY_MARKER not in cls.__dict__:
        return "entity"
    if is_value_class(cls):
        return "value"
    if cls.__dict__.get(EVENT_MARKER) is True:
        return "event"
    return None


def _label(item: object) -> str:
    return item.__qualname__ if isinstance(item, type) else repr(item)
