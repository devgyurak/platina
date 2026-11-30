"""Variant C: `dataclass_transform` and the table keywords on the base class's
`__init_subclass__` (as variant A), plus a metaclass used only at run time (to build slots)."""

from typing import Any, Self, dataclass_transform

from platina import column, pk, version_column


class EntityMeta(type):
    def __new__(
        mcs, name: str, bases: tuple[type, ...], namespace: dict[str, Any], **kwargs: Any
    ) -> EntityMeta:
        return super().__new__(mcs, name, bases, namespace, **kwargs)


@dataclass_transform(
    kw_only_default=True, frozen_default=True, field_specifiers=(column, pk, version_column)
)
class Entity(metaclass=EntityMeta):
    def __init_subclass__(cls, *, table: str, aggregate_root: bool = False, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)

    def set(self, *ops: object) -> object:
        raise NotImplementedError

    @classmethod
    def ref(cls, id: object, /) -> Self:
        raise NotImplementedError
