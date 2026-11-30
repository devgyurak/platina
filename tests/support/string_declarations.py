"""``Entity`` and ``@event`` declarations in a module with ``from __future__ import annotations``.

Every annotation in this module is a string, which ``Entity`` and ``@event`` reject (#9 part B2),
as ``@value`` does (``tests/support/string_annotations.py``, part B1): the descriptors resolve
annotations lazily with ``annotationlib`` and need real objects. A module of its own, so the B1
helper does not import names that B2 adds.
"""

from __future__ import annotations

from decimal import Decimal

from platina import Col, Entity, Id, event, pk


def declare_entity_with_string_annotations() -> type[object]:
    class Stringly(Entity, table="stringly"):
        id: Col[Id[Stringly]] = pk()
        name: Col[str]

    return Stringly


def declare_event_with_string_annotations() -> type[object]:
    @event(aggregate=lambda: Stringly.amount)
    class Stringly:
        amount: Col[Decimal]

    return Stringly
