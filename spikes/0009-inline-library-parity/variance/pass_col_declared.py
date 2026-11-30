"""Variance of `Column` in col_declared: the lines both checkers must accept."""

from col_declared import Column


class Base: ...


class Sub(Base): ...


def owner_covariant(c: Column[Sub, int]) -> Column[Base, int]:
    return c
