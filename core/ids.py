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
