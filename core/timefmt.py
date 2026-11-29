"""Time helpers. Timestamps are stored as naive UTC (USE_TZ = False), like Dify's columns."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def utcnow_seconds() -> datetime:
    return utcnow().replace(microsecond=0)


def epoch(value: datetime | None) -> int | None:
    """Seconds since 1970 for a naive UTC datetime (the console's *_at fields)."""
    return None if value is None else int(value.replace(tzinfo=UTC).timestamp())


def iso_z(value: datetime | None) -> str | None:
    """ISO 8601 with microseconds and a Z suffix (personal access token fields)."""
    return None if value is None else value.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def iso_seconds(value: datetime | None) -> str | None:
    return None if value is None else value.strftime("%Y-%m-%dT%H:%M:%S")
