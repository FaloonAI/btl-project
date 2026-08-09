from __future__ import annotations

from datetime import datetime, timezone


def cache_is_fresh(computed_at: str, ttl_seconds: int, now: datetime | None = None) -> bool:
    if ttl_seconds <= 0:
        return False
    current = now or datetime.now(timezone.utc)
    computed = datetime.fromisoformat(computed_at)
    if computed.tzinfo is None:
        computed = computed.replace(tzinfo=timezone.utc)
    return (current - computed).total_seconds() <= ttl_seconds
