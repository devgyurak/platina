"""The database of ``tests/venue`` (#83)."""

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier, get_ident
from typing import Any, Final, Literal

import anyio

from platina import App, Bound, Pool, RunResult
from platina.migrate import apply_internal_schema
from tests.support.commits import key
from tests.support.schema import create_tables, store, stored
from tests.venue.models import (
    Booking,
    Coupon,
    Customer,
    Hold,
    Seat,
    Show,
    Ticket,
    coupons,
)
from tests.venue.usecases import checkout, hold_seat, redeem

type Variant = Literal["run", "run_sync"]

COUPON: Final = {
    "rate": Decimal("0.10"),
    "active": True,
    "usage_limit": None,
    "used": 0,
    "once_per_customer": False,
    "single_use": False,
}
SOLD, CANCELLED, FREE, NEAR, FAR = 51, 52, 53, 54, 55


def _app(dsn: str) -> App:
    return App(dsn=dsn, modules=["tests.venue"], pool=Pool(max_size=10))


def _by_id(*rows: dict[str, Any]) -> dict[Any, dict[str, Any]]:
    return {row["id"]: row for row in rows}


def fill_venue(dsn: str) -> None:
    """Customers 1 (100), 2 (100) and 3 (1); their pending bookings 11, 12 and 13 of 50 each, 14, a
    second one of customer 1, and the paid 15 and the cancelled 16 of customer 2. The coupons
    ``ten`` (21), ``last`` (22, one use left), ``once`` (23, once per customer), ``single`` (24) and
    ``old`` (25, not active). The show 41 keeps a distance of 3; its seats are SOLD at 0, CANCELLED
    at 10, FREE at 20, NEAR at 22 and FAR at 40, and 56, blocked, at 60."""
    entities = _app(dsn).seal().entities
    create_tables(dsn, entities)
    apply_internal_schema(dsn)
    bookings = [(11, 1), (12, 2), (13, 3), (14, 1)]
    places = {SOLD: 0, CANCELLED: 10, FREE: 20, NEAR: 22, FAR: 40, 56: 60}
    store(
        dsn,
        entities,
        {
            Customer: _by_id(
                *({"id": key(n), "balance": balance} for n, balance in ((1, 100), (2, 100), (3, 1)))
            ),
            Booking: _by_id(
                *(_booking(number, customer, "pending") for number, customer in bookings),
                _booking(15, 2, "paid"),
                _booking(16, 2, "cancelled"),
            ),
            Coupon: _by_id(
                {**COUPON, "id": key(21), "code": "ten"},
                {**COUPON, "id": key(22), "code": "last", "usage_limit": 3, "used": 2},
                {**COUPON, "id": key(23), "code": "once", "once_per_customer": True},
                {**COUPON, "id": key(24), "code": "single", "single_use": True},
                {**COUPON, "id": key(25), "code": "old", "active": False},
            ),
            Show: _by_id({"id": key(41), "allow_blocked": False, "min_distance": 3}),
            Seat: _by_id(
                *(
                    {
                        "id": key(number),
                        "show_id": key(41),
                        "x": x,
                        "y": 0,
                        "blocked": number == 56,
                        "version": 1,
                    }
                    for number, x in places.items()
                )
            ),
            Ticket: _by_id(
                {"id": key(61), "seat_id": key(SOLD), "booking_id": key(15)},
                {"id": key(62), "seat_id": key(CANCELLED), "booking_id": key(16)},
            ),
        },
    )


def _booking(number: int, customer: int, status: str) -> dict[str, Any]:
    return {"id": key(number), "customer_id": key(customer), "status": status, "total": 50}


class Venue:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.app = _app(dsn)
        self.entities = self.app.seal().entities

    def run(self, variant: Variant, bound: Bound) -> RunResult:
        if variant == "run_sync":
            with self.app:
                return self.app.run_sync(bound)
        return anyio.run(self._run, bound)

    async def _run(self, bound: Bound) -> RunResult:
        async with self.app:
            return await self.app.run(bound)

    def together(self, *bounds: Bound) -> list[str]:
        """Run them at the same time; how each ended: ``committed`` or the error's class."""
        start = Barrier(len(bounds))

        def one(bound: Bound) -> str:
            start.wait()
            try:
                self.app.run_sync(bound)
            except Exception as error:
                return type(error).__name__
            return "committed"

        with self.app, ThreadPoolExecutor(len(bounds)) as pool:
            return sorted(pool.map(one, bounds))

    def rows(self, cls: type[object], *names: str) -> list[tuple[Any, ...]]:
        """These columns of every row, by key."""
        found = stored(self.dsn, self.entities)[cls]
        return [tuple(found[one][name] for name in names) for one in sorted(found)]

    def hold(self, seat: int, customer: int, *, minutes: int) -> None:
        """A hold of ``customer`` that ends ``minutes`` from now."""
        tables = stored(self.dsn, self.entities)
        row = {
            "id": key(70 + seat),
            "seat_id": key(seat),
            "customer_id": key(customer),
            "expires_at": datetime.now(UTC) + timedelta(minutes=minutes),
        }
        store(self.dsn, self.entities, {**tables, Hold: {**tables[Hold], row["id"]: row}})


def buying(booking: int, code: str) -> Bound:
    return checkout.bind(booking=Booking.ref(key(booking)), coupon=coupons.by_code(code))


class FirstTime:
    """A barrier for ``parties`` threads that lets a thread pass that was there before: a repeated
    attempt finds nobody to wait for."""

    def __init__(self, parties: int) -> None:
        self._barrier = Barrier(parties, timeout=10)
        self._seen: set[int] = set()

    def wait(self) -> None:
        if get_ident() not in self._seen:
            self._seen.add(get_ident())
            self._barrier.wait()


def redeeming(customers: Sequence[int]) -> list[Bound]:
    """One use of the coupon ``once`` for each customer; all have read before one writes."""
    meeting = FirstTime(len(customers))
    ids: Sequence[Any] = [key(number) for number in customers]
    return [
        redeem.bind(coupon=coupons.by_code("once"), customer_id=one, meeting=meeting) for one in ids
    ]


def holding(seat: int, customer: int) -> Bound:
    ids: Sequence[Any] = [key(customer)]
    return hold_seat.bind(seat=Seat.ref(key(seat)), show=Show.ref(key(41)), customer_id=ids[0])
