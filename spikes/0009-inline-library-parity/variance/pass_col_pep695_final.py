"""Variance of `Column` in col_pep695_final: the lines both checkers must accept."""

from col_pep695_final import Column


class Base: ...


class Sub(Base): ...


def owner_covariant(c: Column[Sub, int]) -> Column[Base, int]:
    return c
