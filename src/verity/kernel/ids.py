"""UUIDv7 identifiers (RFC 9562): time-ordered, index-friendly, safe to expose.

Python 3.14 ships ``uuid.uuid7``; this implementation keeps 3.12 support.
"""

import os
import time
import uuid


def uuid7(timestamp_ms: int | None = None) -> uuid.UUID:
    """Return a UUIDv7: 48-bit Unix ms timestamp, version 7, variant 10, 74 random bits."""
    ms = time.time_ns() // 1_000_000 if timestamp_ms is None else timestamp_ms
    if not 0 <= ms < 1 << 48:
        raise ValueError("timestamp out of range for UUIDv7")
    rand = int.from_bytes(os.urandom(10), "big")  # 80 bits, 74 used
    rand_a = (rand >> 62) & 0xFFF  # 12 bits
    rand_b = rand & ((1 << 62) - 1)  # 62 bits
    value = (ms << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    return uuid.UUID(int=value)


def new_id() -> uuid.UUID:
    """Identifier for a new entity."""
    return uuid7()
