"""``@value``: an immutable value object whose fields are ``Col[...]`` (design 4.2, ADR-0004).

``Money(amount=Decimal(1))`` is built with the keyword constructor, like entities and events
(ADR-0003 Decision 2), and two values are equal and ordered by their fields in declaration order
(ADR-0003 Decision 5). ``Money.amount`` is a ``Column[Money, Decimal]``, used by embedded paths.

The methods are generated as closures over the field tuple, not with ``dataclasses``: dataclass
would read a ``Col`` class attribute as a default by calling ``__get__(None, cls)``, and the core
cannot compile code (A106). Phase 1a rejects what it does not define yet, when the class is
decorated (``declare``'s rules): fields other than ``column``, server defaults, fields inherited
from a base, and ``@value`` on an entity. A subclass of a value is rejected when it is defined.
A ``__repr__`` the class defines is kept.
"""

from typing import dataclass_transform

from platina.core.errors import UsageError
from platina.core.model import declare
from platina.core.model.constraints import reject_constraints
from platina.core.model.specifiers import column
from platina.core.schema.types import VALUE_CLASS_MARKER, is_value_class

_GENERATED = (
    "__init__",
    "__eq__",
    "__hash__",
    "__lt__",
    "__le__",
    "__gt__",
    "__ge__",
    "__setattr__",
    "__delattr__",
    "__init_subclass__",
    "__match_args__",
    "__signature__",
    "__slots__",
)


@dataclass_transform(
    kw_only_default=True, frozen_default=True, order_default=True, field_specifiers=(column,)
)
def value[C](cls: type[C], /) -> type[C]:
    """Declare ``cls`` a value object (``@value class Money: amount: Col[Decimal]``)."""
    declare.reject_entity(cls, "@value")
    if is_value_class(cls):
        raise UsageError(
            f"@value is applied to {cls.__qualname__} twice",
            entity=cls,
            hint="decorate the class once",
        )
    declare.reject_generated(cls, _GENERATED, "@value")
    declare.reject_post_init(cls, "@value")
    reject_constraints(cls, "@value")
    names = declare.annotated_fields(cls, kind="value")
    declare.reject_inherited_fields(cls, "value")
    for name in names:
        declare.field(cls, name, kinds=("column",), kind="value", server_default=False)
    declare.claim_record(cls, names)
    declare.install(cls, declare.record_members(cls, names, "value", ordered=True))
    setattr(cls, VALUE_CLASS_MARKER, True)
    return cls
