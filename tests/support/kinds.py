"""An entity with a column for every row of the type mapping (design 8.2), written and read back
through whole runs (#103)."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import count
from typing import Any, Final, LiteralString, cast

import psycopg
from psycopg.conninfo import make_conninfo

from tests.support.commits import key
from tests.support.database import fetch_plain
from tests.support.engine_runs import with_tables
from tests.support.real_runs import run_real
from tests.support.replay import RunId, prepared
from tests.support.runners import Variant

_SOURCE: Final = """
from decimal import Decimal
from enum import Enum
from uuid import UUID
from platina import insert


class Paint(Enum):
    RED = "r"
    BLUE = "it's blue"


class Kinds(Entity, table="kinds"):
    id: Col[Id[Kinds]] = pk()
    whole: Col[int]
    ratio: Col[float]
    amount: Col[Decimal]
    flag: Col[bool]
    text: Col[str]
    short: Col[str] = column(length=5)
    day: Col[date]
    at: Col[datetime]
    other: Col[UUID]
    paint: Col[Paint]
    price: Col[Money] = embedded(prefix="price_")
    maybe: Col[int | None] = column(default=None)
    label: Col[str | None] = column(default=None)


@usecase
def act() -> Changes:
    return insert(Kinds(**VALUES))


@usecase
def read(kinds: Kinds) -> Changes:
    CALLS.append(kinds)
    return Changes()
"""


PLAIN: Final = {
    "whole": 1,
    "ratio": 0.5,
    "amount": Decimal(1),
    "flag": True,
    "text": "",
    "short": "",
    "day": date(2026, 1, 1),
    "at": datetime(2026, 1, 1, tzinfo=UTC),
    "other": key(7),
    "maybe": None,
    "label": None,
}


class Kinds:
    """One row of the entity, inserted by a run and loaded by later ones. ``settings`` are what a
    server, a database or a role may set for each session."""

    def __init__(
        self, dsn: str, settings: str = "", /, *, variant: Variant = "sync", **values: object
    ) -> None:
        self._dsn = dsn
        self._variant: Variant = variant
        self._run_ids = count(2)
        self._set = make_conninfo(dsn, options=settings)
        self._given = with_tables(dsn, prepared(_SOURCE, ""))
        module = self._given.module
        paint = module.Paint(values.pop("paint", "r"))
        price = module.Money(amount=values.pop("price", 1))
        vars(module)["VALUES"] = {**PLAIN, "paint": paint, "price": price, **values}
        run_real(variant, self._set, self._given.engine())

    def column(self, name: str) -> object:
        """The stored value as text, as PostgreSQL shows it."""
        ((stored,),) = fetch_plain(
            self._dsn, cast("LiteralString", f"SELECT {name}::text FROM kinds")
        )
        return stored

    def overwrite(self, name: str, literal: str) -> None:
        """What another program wrote."""
        with psycopg.connect(self._dsn) as conn:
            conn.execute(cast("LiteralString", f"UPDATE kinds SET {name} = '{literal}'"))

    def loaded(self) -> Any:
        module = self._given.module
        reading = replace(
            self._given,
            record=self._given.others["read"],
            arguments={"kinds": module.Kinds.ref(key(1001))},
        )
        run_real(self._variant, self._set, reading.engine(RunId(f"run-{next(self._run_ids)}")))
        return module.CALLS[-1]
