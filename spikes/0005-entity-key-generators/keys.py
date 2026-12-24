"""Key generators of spike 0005: uuid7, uuid4 and the time-bucketed tbucket (UUIDv8).

tbucket layout (RFC 9562 UUIDv8, custom): bits 0-31 = floor(unix_time_ms / 60000) (the minute,
big-endian), bits 32-47 random, bits 48-51 version 8, bits 52-63 random, bits 64-65 variant 10,
bits 66-127 random - 90 random bits.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable

BUCKET_MS = 60_000


def minute_now() -> int:
    return time.time_ns() // 1_000_000 // BUCKET_MS


def tbucket_for(minute: int) -> uuid.UUID:
    rnd = int.from_bytes(os.urandom(12))  # 96 random bits, 90 used
    r16 = (rnd >> 80) & 0xFFFF
    r12 = (rnd >> 68) & 0xFFF
    r62 = rnd & ((1 << 62) - 1)
    value = (minute & 0xFFFFFFFF) << 96 | r16 << 80 | 0x8 << 76 | r12 << 64 | 0b10 << 62 | r62
    return uuid.UUID(int=value)


def tbucket() -> uuid.UUID:
    return tbucket_for(minute_now())


def uuid4() -> uuid.UUID:
    return uuid.uuid4()


def uuid7() -> uuid.UUID:
    return uuid.uuid7()


GENERATORS: dict[str, Callable[[], uuid.UUID]] = {
    "uuid7": uuid7,
    "uuid4": uuid4,
    "tbucket": tbucket,
}


def preload_keys(kind: str, n: int, *, per: int = 1) -> list[uuid.UUID]:
    """n groups of `per` keys in insert (chronological) order. tbucket groups get past minutes,
    1,000 groups per minute, the last group in the minute before the current one."""
    if kind != "tbucket":
        gen = GENERATORS[kind]
        return [gen() for _ in range(n * per)]
    m0 = minute_now()
    minutes = -(-n // 1000)
    out = []
    for i in range(n):
        minute = m0 - minutes + i // 1000
        out.extend(tbucket_for(minute) for _ in range(per))
    return out


def next_boundary(min_lead_s: float) -> float:
    """Unix time of the next minute boundary at least min_lead_s seconds from now."""
    now = time.time()
    b = (int(now) // 60 + 1) * 60
    while b - now < min_lead_s:
        b += 60
    return float(b)
