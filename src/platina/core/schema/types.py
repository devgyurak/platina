"""Types the metadata and the type mapping recognise (design section 4.2; ADR-0012).

They live in ``schema`` because the type mapping reads them and ``schema`` cannot import the
declarations in ``model``; the class markers are here too, since more than one module of
``model`` reads them (``fields`` cannot import ``declare``).
"""

from typing import Generic, Literal, TypeVar
from uuid import UUID

_E = TypeVar("_E")

type Generated = Literal["uuid7", "identity", "projection"]
"""How ``pk(generated=...)`` fills a new entity's key."""

type EnumAs = Literal["text", "native"]
"""How ``column(enum_as=...)`` stores an enum: its values as text, or a PostgreSQL enum type."""

VALUE_CLASS_MARKER = "__platina_value__"
"""The class attribute ``@value`` sets; read through :func:`is_value_class`."""

EVENT_MARKER = "__platina_event__"
"""The class attribute ``@event`` sets; read through :func:`is_event_class`."""

ENTITY_MARKER = "__platina_entity__"
"""The attribute ``Entity`` sets on itself; read through :func:`is_entity_class`."""


class Id(UUID, Generic[_E]):  # noqa: UP046 - PEP 695 cannot declare variance (ADR-0004 Decision 3)
    """The key of an entity ``E`` (``Col[Id[Order]]``): a UUID tied to its entity by type.

    Invariant in ``E``: entities do not inherit from each other (ADR-0003), and ``Id[Order]`` is
    never an ``Id[User]``.
    """

    __slots__ = ()


def is_value_class(tp: object) -> bool:
    """Whether ``tp`` was declared with ``@value`` itself (a subclass does not inherit the mark)."""
    return isinstance(tp, type) and tp.__dict__.get(VALUE_CLASS_MARKER) is True


def is_event_class(cls: type[object], /) -> bool:
    """Whether ``cls`` was declared with ``@event`` itself."""
    return cls.__dict__.get(EVENT_MARKER) is True


def is_entity_class(cls: type[object], /) -> bool:
    """Whether ``cls`` is ``Entity`` or derives from it."""
    return any(ENTITY_MARKER in base.__dict__ for base in cls.__mro__)
