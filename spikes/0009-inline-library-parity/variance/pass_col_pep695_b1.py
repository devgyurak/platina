"""Variance of `Column` in col_pep695_b1: the lines both checkers must accept."""

from col_pep695_b1 import Column


class Base: ...


class Sub(Base): ...


def owner_covariant(c: Column[Sub, int]) -> Column[Base, int]:
    return c
