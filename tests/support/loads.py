"""A shop whose use cases load, for the seal checks and the plans of #14.

Every test gets classes of its own: ``shop(...)`` builds the module from source, with the
repository lines, the declarations and the parameters of the use case ``act`` it is given.

This module must not use ``from __future__ import annotations``: ``Entity`` rejects string
annotations.
"""

import types
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from hypothesis import strategies as st

from platina.core.model.registry import collect
from platina.core.model.seal import seal_entities
from platina.core.model.seal_usecases import seal_usecases
from platina.core.plan.load_plan import (
    DependencyCycle,
    LoadPlan,
    RelationLoad,
    stage_numbers,
)
from platina.core.plan.usecases import UsecaseRecord
from tests.support.seal import build_module

MODULE: Final = "shop.usecases"
_NO_TABLES: Final[Mapping[str, str]] = types.MappingProxyType({})
ACT: Final = f"{MODULE}.act"

HEADER: Final = """
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Annotated

from platina import (
    INJECTED, Changes, Col, Entity, Finder, Id, Load, Now, Owned, Profile, Rel, Repository, column,
    embedded, fk, many_to_one, one_to_many, owns_many, parent_fk, pk, usecase, value,
)
from platina.core.changes.types import RowSet


@value
class Money:
    amount: Col[int]


class User(Entity, table="users"):
    id: Col[Id[User]] = pk()
    roles: Rel[list[Role]] = one_to_many(lambda: Role.user_id)


class Role(Entity, table="roles"):
    id: Col[Id[Role]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    parent_id: Col[Id[Role] | None] = fk(lambda: Role, default=None)
    parent: Rel[Role | None] = many_to_one(via=lambda: Role.parent_id)
    user: Rel[User] = many_to_one(via=lambda: Role.user_id)


class Wallet(Entity, table="wallets"):
    id: Col[Id[Wallet]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User, unique=True)
    order_id: Col[Id[Order]] = fk(lambda: Order)
    owner: Rel[User] = many_to_one(via=lambda: Wallet.user_id)


class Order(Entity, table="orders", aggregate_root=True):
    id: Col[Id[Order]] = pk()
    user_id: Col[Id[User]] = fk(lambda: User)
    number: Col[int] = column(unique=True)
    count: Col[int]
    due: Col[date]
    paid_at: Col[datetime | None] = column(default=None)
    price: Col[Money] = embedded(prefix="price_")
    user: Rel[User] = many_to_one(via=lambda: Order.user_id)
    items: Owned[list[Item]] = owns_many(lambda: Item.order_id)


class Item(Entity, table="items"):
    id: Col[Id[Item]] = pk()
    order_id: Col[Id[Order]] = parent_fk(lambda: Order)
    count: Col[int]
    note: Col[str | None] = column(default=None)
    created_at: Col[datetime]
    price: Col[Money] = embedded(prefix="price_")
    allocations: Rel[list[Allocation]] = one_to_many(
        lambda: Allocation.item_id, order_by=lambda: Allocation.at
    )


class Allocation(Entity, table="allocations"):
    id: Col[Id[Allocation]] = pk()
    item_id: Col[Id[Item]] = fk(lambda: Item)
    at: Col[datetime]
    size: Col[int]


START = datetime(2026, 11, 26, 9, 14, 3, tzinfo=UTC)


class Items(list[Item]):
    pass


class Named(Items):
    pass


def user_wallet(order: Order) -> Wallet | None:
    return None


def wallet_of(order: Order) -> Wallet:
    return Wallet.ref(order.id)


def items_of(order: Order) -> list[Item]:
    return []

"""


def shop(
    parameters: str,
    *,
    before: str = "",
    repository: str = "pass",
    file: str = "<string>",
    tables: Mapping[str, str] = _NO_TABLES,
) -> types.ModuleType:
    """The shop with ``before``, ``class Orders(Repository[Order]): <repository>`` and
    ``def act(<parameters>)``, in this order. ``tables`` gives tables of the shop other names."""
    header = HEADER
    for name, other in tables.items():
        header = header.replace(f'table="{name}"', f'table="{other}"')
    return build_module(
        f"{header}\nclass Orders(Repository[Order]):\n    {repository}\n\norders = Orders()\n"
        f"{before}\n\n@usecase\ndef act({parameters}) -> Changes:\n    return Changes()\n",
        name=MODULE,
        file=file,
    )


def seal(module: types.ModuleType) -> Mapping[str, UsecaseRecord]:
    registry = collect([module])
    return seal_usecases(registry, seal_entities(registry))


def record_of_act(parameters: str, **given: Any) -> UsecaseRecord:
    return seal(shop(parameters, **given))[ACT]


def plan_of(parameters: str, **given: Any) -> LoadPlan:
    return record_of_act(parameters, **given).loads


def wheres(loads: Sequence[RelationLoad]) -> list[object]:
    """What limits each relation, with those of its own relations after it."""
    return [one for load in loads for one in (load.where, *wheres(load.children))]


def names(plan: LoadPlan) -> list[list[str]]:
    """The parameters each stage loads."""
    return [[load.parameter for load in stage] for stage in plan.stages]


def tree(loads: Sequence[RelationLoad]) -> list[object]:
    """Each relation as its name, or ``(name, amount, children)`` when there is more to say."""
    return [
        (load.relation.name, load.amount, tree(load.children))
        if load.children or load.amount != "rows"
        else load.relation.name
        for load in loads
    ]


# --------------------------------------------------------------------------- the stage law


@dataclass(frozen=True)
class Dependencies:
    """Loads without a cycle: each reads only loads before it."""

    folded: dict[str, str | None]
    after: dict[str, tuple[str, ...]]


@st.composite
def dependencies(draw: st.DrawFn) -> Dependencies:
    folded: dict[str, str | None] = {}
    after: dict[str, tuple[str, ...]] = {}
    known: list[str] = []
    for index in range(draw(st.integers(1, 8))):
        name = f"p{index}"
        kind = draw(st.sampled_from(["root", "folded", "after"]))
        if kind == "after":
            sources = st.lists(st.sampled_from([*known, "value"]), max_size=3, unique=True)
            after[name] = tuple(draw(sources))
        else:
            source = draw(st.sampled_from(known)) if known and kind == "folded" else None
            folded[name] = source
        known.append(name)
    order = draw(st.permutations(known))
    return Dependencies(
        {name: folded[name] for name in order if name in folded},
        {name: after[name] for name in order if name in after},
    )


def stages_run(given: Dependencies) -> dict[str, int]:
    """The reference: in each round, load everything whose inputs an earlier round loaded; a
    folded load goes with its source."""
    done: dict[str, int] = {"value": 1}
    pending = {**given.folded, **given.after}
    done.update({name: 1 for name, source in given.folded.items() if source is None})
    stage = 1
    while len(done) <= len(pending):
        ready = {
            name: stage
            for name, sources in given.after.items()
            if name not in done and stage > 1 and all(done.get(s, stage) < stage for s in sources)
        }
        done.update(ready)
        for _ in given.folded:
            done.update(
                {
                    name: done[source]
                    for name, source in given.folded.items()
                    if source is not None and source in done and name not in done
                }
            )
        stage += 1
    del done["value"]
    return done


def cycle_of(folded: dict[str, str | None], after: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    try:
        stage_numbers(folded, after)
    except DependencyCycle as cycle:
        return cycle.names
    raise AssertionError("no cycle")


def places(declarations: Sequence[Any]) -> list[tuple[str, int]]:
    """Where each was written: the file, and the line counted from the first one's."""
    found = [one.__platina_location__ for one in declarations]
    return [(place.file, place.line - found[0].line) for place in found]
