"""Use cases 4 and 7 of spike 0002 with ``Load.after``, as their files have it, and without
(throwaway; from the review). ``bench.py loads`` prints the stages of the sealed plans."""

from collections.abc import Sequence
from typing import Annotated

from platina import (
    INJECTED,
    Changes,
    Col,
    Entity,
    Id,
    Load,
    Owned,
    Profile,
    Rel,
    fk,
    many_to_one,
    owns_many,
    parent_fk,
    pk,
    usecase,
    version_column,
)


class Coupon(Entity, table="fold_coupons", aggregate_root=True):
    id: Col[Id[Coupon]] = pk()
    used: Col[int]


class Variant(Entity, table="fold_variants", aggregate_root=True):
    id: Col[Id[Variant]] = pk()
    stocks: Owned[list[Stock]] = owns_many(lambda: Stock.variant_id)


class Stock(Entity, table="fold_stocks"):
    id: Col[Id[Stock]] = pk()
    variant_id: Col[Id[Variant]] = parent_fk(lambda: Variant)
    quantity: Col[int]


class Purchase(Entity, table="fold_purchases", aggregate_root=True):
    id: Col[Id[Purchase]] = pk()
    coupon_id: Col[Id[Coupon] | None] = fk(lambda: Coupon)
    total: Col[int]
    lines: Owned[list[Line]] = owns_many(lambda: Line.purchase_id)
    version: Col[int] = version_column()


class Line(Entity, table="fold_lines"):
    id: Col[Id[Line]] = pk()
    purchase_id: Col[Id[Purchase]] = parent_fk(lambda: Purchase)
    variant_id: Col[Id[Variant]] = fk(lambda: Variant)
    variant: Rel[Variant] = many_to_one(via=lambda: Line.variant_id)


def variants_of(purchase: Purchase) -> list[Variant]:
    return [Variant.ref(line.variant_id) for line in purchase.lines]


variants_after = Load.after(variants_of).load(Variant.stocks)
with_variants = Profile(Purchase.lines.load(Line.variant.load(Variant.stocks)))


@usecase
def allocate_after(
    purchase: Annotated[Purchase, Load(Purchase.lines)],
    variants: Annotated[Sequence[Variant], variants_after] = INJECTED,
) -> Changes:
    return Changes()


@usecase
def allocate_nested(purchase: Annotated[Purchase, with_variants]) -> Changes:
    return Changes()


def used_coupon(purchase: Purchase) -> Coupon | None:
    return None if purchase.coupon_id is None else Coupon.ref(purchase.coupon_id)


coupon_after = Load.after(used_coupon)
coupon_when = Load.when(Purchase.coupon_id.is_not_null(), match=Coupon.id == Purchase.coupon_id)


@usecase
def expire_after(
    purchase: Purchase, coupon: Annotated[Coupon | None, coupon_after] = INJECTED
) -> Changes:
    return Changes()


@usecase
def expire_when(
    purchase: Purchase, coupon: Annotated[Coupon | None, coupon_when] = INJECTED
) -> Changes:
    return Changes()
