"""Variant B2: PEP 695, inferred variance, with the members the later build PRs add (`to`, `path`)
and the extra member spike 0001 L6 needed (`value_type`, returning T)."""


class Op[O]:
    pass


class Column[O, T]:
    __slots__ = ("_name", "_owner")

    def __init__(self, owner: type[O], name: str) -> None:
        self._owner = owner
        self._name = name

    @property
    def owner(self) -> type[O]:
        return self._owner

    @property
    def value_type(self) -> T:
        raise NotImplementedError

    def to(self, value: T, /) -> Op[O]:
        raise NotImplementedError

    def path[U](self, field: Column[T, U], /) -> Column[O, U]:
        raise NotImplementedError
