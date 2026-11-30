"""Variant E: as A, with `__init__` and `__setattr__` visible to the checkers on `Entity`."""

from typing import Self, dataclass_transform

from platina import column, pk, version_column


@dataclass_transform(
    kw_only_default=True, frozen_default=True, field_specifiers=(column, pk, version_column)
)
class Entity:
    __slots__ = ("__platina_state__",)

    def __init_subclass__(cls, *, table: str, aggregate_root: bool = False) -> None:
        super().__init_subclass__()

    def __init__(self, **values: object) -> None:
        raise NotImplementedError

    def __setattr__(self, name: str, value: object, /) -> None:
        raise NotImplementedError

    def set(self, *ops: object) -> object:
        raise NotImplementedError

    @classmethod
    def ref(cls, id: object, /) -> Self:
        raise NotImplementedError

    @classmethod
    def where(cls, pred: object, /) -> object:
        raise NotImplementedError

    @classmethod
    def stub(cls, **fields: object) -> Self:
        raise NotImplementedError

    def delete(self) -> object:
        raise NotImplementedError
