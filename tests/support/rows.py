"""Reading many rows at once."""

from collections.abc import Iterable
from typing import Any


def each(rows: Iterable[object], name: str) -> list[Any]:
    """The attribute ``name`` of every row."""
    return [getattr(row, name) for row in rows]
