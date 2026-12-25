"""Rows for the shop of ``tests/support/loads.py``, and for the odd names of ``sql.py`` (#16)."""

import types
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from platina import insert
from platina.core.changes.changes import record_of
from platina.core.planner.commit import plan_commit
from platina.core.snapshot.moves import step_scope
from platina.drivers.interface import Statement
from tests.support.commits import key, new
from tests.support.sql import ODD, Counter, Odd, Size, odd_compiler

AT = datetime(2026, 12, 1, tzinfo=UTC)


def shop_rows(module: types.ModuleType) -> dict[type[object], dict[Any, dict[str, Any]]]:
    """User 1 has order 11 with items 21 (count 1), 22 (count 5) and 23 (count 9), and wallet 41;
    user 2 has order 12 without items and no wallet. Item 22 has the allocations 31 and, an hour
    earlier, 32.

    Roles 51 -> 52 -> 53 -> 51 are a cycle that user 1 enters at 51; 61 -> 62 -> 63 -> 64 end at
    64, and user 2 enters at 61."""
    order = {"count": 3, "due": date(2026, 12, 2), "paid_at": None, "price_amount": 10}
    item = {"order_id": key(11), "note": None, "created_at": AT, "price_amount": 4}
    role = {"parent_id": None}
    return {
        module.User: _by_key({"id": key(1)}, {"id": key(2)}, {"id": key(3)}),
        module.Role: _by_key(
            {**role, "id": key(51), "user_id": key(1), "parent_id": key(52)},
            {**role, "id": key(52), "user_id": key(3), "parent_id": key(53)},
            {**role, "id": key(53), "user_id": key(3), "parent_id": key(51)},
            {**role, "id": key(61), "user_id": key(2), "parent_id": key(62)},
            {**role, "id": key(62), "user_id": key(3), "parent_id": key(63)},
            {**role, "id": key(63), "user_id": key(3), "parent_id": key(64)},
            {**role, "id": key(64), "user_id": key(3)},
        ),
        module.Order: _by_key(
            {**order, "id": key(11), "user_id": key(1), "number": 7},
            {**order, "id": key(12), "user_id": key(2), "number": 8},
        ),
        module.Item: _by_key(
            {**item, "id": key(23), "count": 9},
            {**item, "id": key(21), "count": 1},
            {**item, "id": key(22), "count": 5},
        ),
        module.Allocation: _by_key(
            {"id": key(31), "item_id": key(22), "at": AT + timedelta(hours=1), "size": 1},
            {"id": key(32), "item_id": key(22), "at": AT, "size": 2},
        ),
        module.Wallet: _by_key({"id": key(41), "user_id": key(1), "order_id": key(11)}),
    }


def _by_key(*rows: dict[str, Any]) -> dict[Any, dict[str, Any]]:
    return {row["id"]: row for row in rows}


def numbers(rows: list[tuple[object, ...]]) -> list[object]:
    """Rows with each key as its number and without what no test reads: the first two values."""
    short = [tuple(map(_number, row[:2])) for row in rows]
    return [row if len(row) > 1 else next(iter(row)) for row in short]


def _number(value: object) -> object:
    return value.int & 0xFFFF if isinstance(value, UUID) else value


# --------------------------------------------------------------------------- odd names


def odd_insert(*, select: str = "a%b") -> list[Statement]:
    """Two rows with values of mixed classes, and a row the database fills."""
    first = new(lambda: Odd(select=select, Select=1, ratio=1, size=Size(width=2.5)), 1)
    second = new(lambda: Odd(select='"', Select=2**40, ratio=0.5, size=Size(width=3)), 2)
    third = new(lambda: Counter(), 3)
    with step_scope():
        changes = insert(first) + insert(second) + insert(third)
    planned = plan_commit(record_of(changes), ODD)
    return [odd_compiler().write(statement) for statement in planned.statements]
