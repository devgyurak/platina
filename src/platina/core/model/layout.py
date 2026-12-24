"""``Layout``: how an entity class stores its columns, built once at class creation (#9).

``entity`` builds it, ``instances`` and ``stubs`` read instances through it, and seal turns it into
``schema.entities``' metadata.
"""

import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from platina.core.errors import UsageError
from platina.core.model.constraints import Check, Index
from platina.core.model.fields import FieldSpec
from platina.core.model.relations import RelationSpec
from platina.core.schema.types import ENTITY_MARKER

LAYOUT = "__platina_layout__"


@dataclass(frozen=True, slots=True)
class Layout:
    """How an entity class stores its columns: names in declaration order, the key's position,
    the constructor, and which columns start without a value."""

    table: str
    aggregate_root: bool
    names: tuple[str, ...]
    specs: tuple[FieldSpec, ...]
    key: int
    signature: inspect.Signature
    parameters: frozenset[str]
    indexes: tuple[Index, ...]
    checks: tuple[Check, ...]
    invariants: tuple[tuple[str, Callable[[], object]], ...]
    """The ``@invariant`` methods' names and ``fields`` lambdas, in class-body order."""
    relations: Mapping[str, RelationSpec]
    """The relations by name, in class-body order; they have no column (read-only mapping)."""


def layout_of(cls: type[object], /) -> Layout:
    """The layout an entity class was declared with; a ``UsageError`` for ``Entity`` itself or a
    class that skipped the class-creation checks."""
    layout = cls.__dict__.get(LAYOUT)
    if isinstance(layout, Layout):
        return layout
    if ENTITY_MARKER in cls.__dict__:
        raise UsageError(
            f"{cls.__qualname__} is the base of entities and cannot be built itself",
            entity=cls,
            hint='declare an entity: `class Order(Entity, table="orders")`',
        )
    # A base before Entity whose __init_subclass__ did not call super() skipped the checks.
    bases = ", ".join(base.__qualname__ for base in cls.__bases__)
    raise UsageError(
        f"{cls.__qualname__} derives from {bases}: an entity derives from Entity only",
        entity=cls,
        hint="declare each entity directly on Entity; share code through functions, not "
        "base classes",
    )
