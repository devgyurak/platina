"""Variant D: as A, plus a metaclass that overrides only `__prepare__` (no `__new__`)."""

from typing import Any, Self, dataclass_transform

from platina import column, pk, version_column


class EntityMeta(type):
    @classmethod
    def __prepare__(mcs, name: str, bases: tuple[type, ...], /, **kwargs: Any) -> dict[str, object]:
        return {}


@dataclass_transform(
    kw_only_default=True, frozen_default=True, field_specifiers=(column, pk, version_column)
)
class Entity(metaclass=EntityMeta):
    def __init_subclass__(cls, *, table: str, aggregate_root: bool = False) -> None:
        super().__init_subclass__()

    def set(self, *ops: object) -> object:
        raise NotImplementedError

    @classmethod
    def ref(cls, id: object, /) -> Self:
        raise NotImplementedError
