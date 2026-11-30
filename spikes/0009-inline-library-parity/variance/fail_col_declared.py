"""Variance of `Column` in col_declared: the lines both checkers must reject."""

from col_declared import Column


class Base: ...


class Sub(Base): ...


def misuse(
    wide: Column[Sub, object],
    narrow: Column[Sub, bool],
    plain: Column[Sub, int],
    base: Column[Base, int],
) -> None:
    # fmt: off
    a: Column[Sub, int] = wide  # expect-error[reportAssignmentType, assignment]: value not contravariant
    b: Column[Sub, int] = narrow  # expect-error[reportAssignmentType, assignment]: value not covariant
    c: Column[Sub, int | None] = plain  # expect-error[reportAssignmentType, assignment]: value not covariant (nullability)
    d: Column[Sub, int] = base  # expect-error[reportAssignmentType, assignment]: owner not contravariant
    # fmt: on
    print(a, b, c, d)
