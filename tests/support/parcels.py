"""Rows that reach one another in two ways, for the tests of what ``chain`` keeps up to date (#13).

A ``Parcel`` is owned by its ``Box``, and a ``Shipment`` lists it and a ``Claim`` points at it
without owning it. A ``Crate`` embeds a value with two numbers.

This module must not use ``from __future__ import annotations``: ``Entity`` rejects string
annotations.
"""

from collections.abc import Callable
from dataclasses import replace
from typing import Any, Final

from hypothesis import strategies as st

from platina import (
    Changes,
    Col,
    Entity,
    Id,
    MovedSnapshotAccess,
    Owned,
    Rel,
    UsageError,
    chain,
    embedded,
    fk,
    insert,
    many_to_one,
    one_to_many,
    owns_many,
    parent_fk,
    pk,
    step,
    value,
)
from platina.core.expr.refs import RelationRef
from platina.core.snapshot.ids import fallback_id, installed
from platina.core.snapshot.moves import step_scope
from platina.core.snapshot.partial import CountedRows
from platina.core.snapshot.storage import LoadedRow, instance_of, state_of


class Shipment(Entity, table="shipments"):
    id: Col[Id[Shipment]] = pk()
    parcels: Rel[list[Parcel]] = one_to_many(lambda: Parcel.shipment_id)


class Box(Entity, table="boxes", aggregate_root=True):
    id: Col[Id[Box]] = pk()
    label: Col[str]
    parcels: Owned[list[Parcel]] = owns_many(lambda: Parcel.box_id)


class Parcel(Entity, table="parcels"):
    id: Col[Id[Parcel]] = pk()
    box_id: Col[Id[Box]] = parent_fk(lambda: Box)
    shipment_id: Col[Id[Shipment] | None] = fk(lambda: Shipment, default=None)
    weight: Col[int]


class Claim(Entity, table="claims"):
    id: Col[Id[Claim]] = pk()
    parcel_id: Col[Id[Parcel] | None] = fk(lambda: Parcel, default=None)
    parcel: Rel[Parcel | None] = many_to_one(via=lambda: Claim.parcel_id)


class Delay(Entity, table="delays"):
    """Its key column has the name of ``Parcel.shipment_id``."""

    id: Col[Id[Delay]] = pk()
    shipment_id: Col[Id[Shipment]] = fk(lambda: Shipment)


@value
class Size:
    width: Col[int]
    height: Col[int]


class Crate(Entity, table="crates"):
    id: Col[Id[Crate]] = pk()
    size: Col[Size] = embedded(prefix="size_")


def packed() -> tuple[Box, Parcel]:
    """A loaded box with one parcel, and another object for the row of that parcel."""
    box = Box.stub(label="a", parcels=[Parcel.stub(weight=1)])
    parcel = box.parcels[0]
    return box, Parcel.stub(id=parcel.id, box_id=box.id, weight=1)


def shipment_counting(number: int) -> Shipment:
    """A loaded shipment that knows only how many parcels it has."""
    shipment = Shipment.stub()
    row = state_of(shipment)
    assert isinstance(row, LoadedRow)
    counted = CountedRows(RelationRef(Shipment, "parcels"), number)
    return instance_of(Shipment, replace(row, relations={"parcels": counted}))


def new_box() -> Changes:
    """A new box with a parcel in it."""
    with installed(fallback_id):
        return insert(Box(label="b"), Box.parcels.add(Parcel(weight=1)))


def new_parcel() -> Parcel:
    with installed(fallback_id):
        return Parcel(weight=1)


# --------------------------------------------------------------------------- objects kept by name

type Move = Callable[[Any, Any, Any], Changes]
"""One step on the box, the shipment and the claim of :func:`stale_reads`."""

_ELSEWHERE: Final = Shipment.stub(parcels=[]).id


def _update(box: Any, at: int, *ops: Any) -> Changes:
    parcels = box.parcels
    return box.set(Box.parcels.update(parcels[at % len(parcels)], *ops)) if parcels else Changes()


def parcel_moves() -> st.SearchStrategy[list[tuple[str, int]]]:
    """Steps by name, each with the parcel it is about."""
    return st.lists(st.tuples(st.sampled_from(sorted(_MOVES)), st.integers(0, 2)), max_size=5)


_MOVES: Final[dict[str, Callable[[int], Move]]] = {
    "weigh": lambda n: lambda box, ship, claim: _update(box, n, Parcel.weight.add(10)),
    "leave": lambda n: lambda box, ship, claim: _update(box, n, Parcel.shipment_id.to(None)),
    "weigh and leave": lambda n: (
        lambda box, ship, claim: _update(
            box, n, Parcel.weight.add(10), Parcel.shipment_id.to(_ELSEWHERE)
        )
    ),
    "claim none": lambda n: lambda box, ship, claim: claim.set(Claim.parcel_id.to(None)),
    "claim none and weigh": lambda n: (
        lambda box, ship, claim: (
            claim.set(Claim.parcel_id.to(None)) + _update(box, n, Parcel.weight.add(10))
        )
    ),
    "add": lambda n: (
        lambda box, ship, claim: box.set(Box.parcels.add(Parcel(shipment_id=ship.id, weight=1)))
    ),
    "remove": lambda n: (
        lambda box, ship, claim: (
            box.set(Box.parcels.remove(box.parcels[n % len(box.parcels)]))
            if box.parcels
            else Changes()
        )
    ),
    "label": lambda n: lambda box, ship, claim: box.set(Box.label.to(str(n))),
}


def _readable(*entities: Any) -> list[Any]:
    """The parcels that can be read from the three entities now."""
    found: list[Any] = []
    for entity, name in zip(entities, ("parcels", "parcels", "parcel"), strict=True):
        try:
            held = getattr(entity, name)
        except UsageError:  # it became unreadable
            continue
        found += held if isinstance(held, (list, tuple)) else [held]
    return [one for one in found if one is not None]


def stale_reads(moves: list[tuple[str, int]], *, passed: bool) -> list[str]:
    """Run the steps in a chain, keeping every parcel object that could be read on the way. Each
    read of one that gives another weight than the row has; a deleted row has none."""
    rows = [Parcel.stub(weight=n) for n in range(1, 4)]
    box = Box.stub(label="a", parcels=rows)
    ship, claim = Shipment.stub(parcels=rows), Claim.stub(parcel=rows[0])
    kept = _readable(box, ship, claim)
    given = (box, ship, claim, *([box.parcels[0]] if passed else []))
    stale: list[str] = []
    with step_scope(), installed(fallback_id), chain(*given) as (c, *views):
        view: Any = views[0]
        kept += _readable(*views[:3])
        for name, number in moves:
            c.run(step(_MOVES[name](number)), *views[:3])
            weights = {one.id: one.weight for one in view.parcels}
            kept += _readable(*views[:3])
            for one in kept:
                try:
                    key, weight = one.id, one.weight
                except MovedSnapshotAccess:
                    continue
                if weights.get(key) != weight:
                    stale.append(f"after {name}: {weight}, the row has {weights.get(key)}")
    return stale
