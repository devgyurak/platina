"""Variant B1: PEP 695, inferred variance, B1's members only (owner, name)."""


class Column[O, T]:
    __slots__ = ("_name", "_owner")

    def __init__(self, owner: type[O], name: str) -> None:
        self._owner = owner
        self._name = name

    @property
    def owner(self) -> type[O]:
        return self._owner

    @property
    def name(self) -> str:
        return self._name
