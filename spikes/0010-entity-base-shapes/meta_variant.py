"""Variant B: `dataclass_transform` on a metaclass; table keywords through the metaclass's
`__new__`."""

from typing import Any, Self, dataclass_transform

from platina import column, pk, version_column


@dataclass_transform(
    kw_only_default=True, frozen_default=True, field_specifiers=(column, pk, version_column)
)
class EntityMeta(type):
    def __new__(
        mcs,
        name: str,
        bases: tuple[type, ...],
        namespace: dict[str, Any],
        *,
        table: str | None = None,
        aggregate_root: bool = False,
        **kwargs: Any,
    ) -> EntityMeta:
        return super().__new__(mcs, name, bases, namespace, **kwargs)


class Entity(metaclass=EntityMeta):
    def set(self, *ops: object) -> object:
        raise NotImplementedError

    @classmethod
    def ref(cls, id: object, /) -> Self:
        raise NotImplementedError
