"""Variant A: `dataclass_transform` on the `Entity` base class, table keywords through
`__init_subclass__` (the spike stubs' shape)."""

from typing import Any, Self, dataclass_transform

from platina import column, pk, version_column


@dataclass_transform(
    kw_only_default=True, frozen_default=True, field_specifiers=(column, pk, version_column)
)
class Entity:
    def __init_subclass__(cls, *, table: str, aggregate_root: bool = False, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)

    def set(self, *ops: object) -> object:
        raise NotImplementedError

    @classmethod
    def ref(cls, id: object, /) -> Self:
        raise NotImplementedError
