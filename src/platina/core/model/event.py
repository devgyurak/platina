"""``@event``: a domain event whose fields are ``Col[...]`` (design 4.2, 4.10).

``OrderPaid(order_id=..., user_id=..., total=..., paid_at=...)`` is built with the keyword
constructor, like entities and values (ADR-0003 Decision 2). An event is immutable, equal and
hashed by its fields in declaration order, and has no order (maintainer, 2026-11-30). In Phase
1a a field is bare: a default or a field specifier is rejected when the class is decorated. The
type level lists ``column`` as a field specifier anyway, so pyright and mypy see the same
constructor; that such a field type-checks is an accepted residual gap (design 8.2).
``aggregate=`` names the column that ties the event to its aggregate
(``lambda: OrderPaid.order_id``); it is stored unevaluated, and seal checks it (#9's seal part).
It is not narrowed to ``Column[C, Id[Any]]`` (maintainer, 2026-11-30): under
``dataclass_transform`` pyright still accepts another class's column, and ``Id[Any]`` would
reject the event of an aggregate with an ``identity`` key (``Col[int]``).
Sequence numbers are filled in by the engine at commit and are not fields (design 8.4).

The other declaration rules are ``@value``'s (maintainer, 2026-11-30): ``@event`` on an entity
or applied twice, string annotations, a quoted type inside ``Col``, an annotation that is not
``Col[...]``, generated members, ``__post_init__`` and inherited fields are rejected when the
class is decorated, and a subclass of an event when it is defined.
"""

from collections.abc import Callable
from typing import Any, dataclass_transform

from platina.core.errors import UsageError
from platina.core.model import declare
from platina.core.model.constraints import reject_constraints
from platina.core.model.fields import Column
from platina.core.model.specifiers import column
from platina.core.schema.types import EVENT_MARKER, is_event_class

AGGREGATE = "__platina_aggregate__"
ORDERED = "__platina_ordered__"

_GENERATED = (
    "__init__",
    "__eq__",
    "__hash__",
    "__setattr__",
    "__delattr__",
    "__init_subclass__",
    "__match_args__",
    "__signature__",
    "__slots__",
)


@dataclass_transform(kw_only_default=True, frozen_default=True, field_specifiers=(column,))
def event[C](
    *, aggregate: Callable[[], Column[Any, Any]], ordered: bool = True
) -> Callable[[type[C]], type[C]]:
    """Declare an event of the aggregate ``aggregate`` returns the key column of. The root's
    ``version`` orders its events, so a run that emits one always writes the root;
    ``ordered=False`` is for an event that needs no order (ADR-0018)."""

    def declare_event(cls: type[C], /) -> type[C]:
        declare.reject_entity(cls, "@event")
        if is_event_class(cls):
            raise UsageError(
                f"@event is applied to {cls.__qualname__} twice",
                entity=cls,
                hint="decorate the class once",
            )
        if not isinstance(ordered, bool):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise UsageError(
                f"@event(ordered={ordered!r}) of {cls.__qualname__} is not True or False",
                entity=cls,
                hint="`ordered=False` for events whose order does not matter",
            )
        declare.reject_generated(cls, _GENERATED, "@event")
        declare.reject_post_init(cls, "@event")
        reject_constraints(cls, "@event")
        names = declare.annotated_fields(cls, kind="event")
        declare.reject_inherited_fields(cls, "event")
        with_value = [name for name in names if name in cls.__dict__]
        if with_value:
            raise UsageError(
                f"{cls.__qualname__}.{with_value[0]} has a default or a field specifier, which "
                "an event's field cannot have in Phase 1a",
                entity=cls,
                field=with_value[0],
                hint=f"declare it bare, `{with_value[0]}: Col[...]`, and pass it to the "
                "constructor",
            )
        for name in names:
            declare.field(cls, name, kinds=("column",), kind="event", server_default=False)
        declare.claim_record(cls, names)
        declare.install(cls, declare.record_members(cls, names, "event", ordered=False))
        setattr(cls, AGGREGATE, aggregate)
        setattr(cls, ORDERED, ordered)
        setattr(cls, EVENT_MARKER, True)
        return cls

    return declare_event
