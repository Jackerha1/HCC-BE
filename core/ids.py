"""Identifier helpers shared by the apps."""

import os
import time
import uuid


def uuid7() -> uuid.UUID:
    """Time-ordered id (RFC 9562 version 7): 48-bit Unix milliseconds, then random bits."""
    value = (int(time.time() * 1000) & ((1 << 48) - 1)) << 80 | int.from_bytes(os.urandom(10), "big")
    value = (value & ~(0xF << 76)) | (0x7 << 76)
    value = (value & ~(0x3 << 62)) | (0x2 << 62)
    return uuid.UUID(int=value)


NO_ROW = "ffffffff-ffff-ffff-ffff-ffffffffffff"  # no row has it: uuid4 and uuid7 set version bits


def lookup_id(value) -> str:
    """A client-supplied id for a query: the canonical UUID text, or an id no row has when it is not a UUID."""
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError):
        return NO_ROW
