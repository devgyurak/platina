"""Variant A: old-style type variables with declared variance (B1's `Column` members only)."""

from typing import Generic, TypeVar

_O_co = TypeVar("_O_co", covariant=True)
_T = TypeVar("_T")


class Column(Generic[_O_co, _T]):  # noqa: UP046 - PEP 695 cannot declare variance (spike 0001 L6)
    __slots__ = ("_name", "_owner")

    def __init__(self, owner: type[_O_co], name: str) -> None:
        self._owner = owner
        self._name = name

    @property
    def owner(self) -> type[_O_co]:
        return self._owner

    @property
    def name(self) -> str:
        return self._name
