"""A ``@value`` declaration in a module with ``from __future__ import annotations``.

Every annotation in this module is a string, which ``@value`` rejects (#9 part B1): the
descriptors resolve annotations lazily with ``annotationlib`` and need real objects.
"""

from __future__ import annotations

from decimal import Decimal

from platina import Col, value


def declare_value_with_string_annotations() -> type[object]:
    @value
    class Stringly:
        amount: Col[Decimal]

    return Stringly
