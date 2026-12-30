"""
Redis-backed fixed-window rate limiter with automatic in-memory fallback.

Designed so that local development or transient Redis outages never crash
API requests while preserving deterministic rate-limit enforcement.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any

import redis
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class RateLimiter:
    """
    Rate limiter backed by Redis with thread-safe in-memory fallback.

    Calling :meth:`check` returns ``(allowed, remaining, reset_seconds)``.
    """

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        redis_client: Any | None = None,
        key_prefix: str = "ratelimit",
        failure_cooldown_seconds: float = 15.0,
    ) -> None:
        self._redis_url = redis_url or get_settings().REDIS_URL
        self._redis_client: Any | None = redis_client
        self._redis_initialized = redis_client is not None
        self._key_prefix = key_prefix
        self._failure_cooldown_seconds = failure_cooldown_seconds
        self._redis_retry_after: float = 0.0

        self._lock = threading.Lock()
        # Maps (key, window_id) -> (count, expires_at_epoch)
        self._memory_buckets: dict[tuple[str, int], tuple[int, float]] = {}

    def _get_redis(self) -> Any | None:
        """Return an active Redis client or ``None`` during failure cooldown."""
        if time.monotonic() < self._redis_retry_after:
            return None
        if not self._redis_initialized:
            self._redis_initialized = True
            try:
                self._redis_client = redis.Redis.from_url(
                    self._redis_url,
                    decode_responses=True,
                    socket_connect_timeout=0.5,
                    socket_timeout=0.5,
                )
            except Exception as exc:
                logger.warning("rate_limiter_redis_init_failed", error=str(exc))
                self._redis_client = None
                self._redis_retry_after = time.monotonic() + self._failure_cooldown_seconds
        return self._redis_client

    def _check_redis(
        self,
        client: Any,
        key: str,
        limit: int,
        window_seconds: int,
        now: float,
    ) -> tuple[bool, int, int]:
        window_id = int(now // window_seconds)
        window_end = (window_id + 1) * window_seconds
        reset_seconds = max(1, int(math.ceil(window_end - now)))
        redis_key = f"{self._key_prefix}:{key}:{window_id}"

        pipe = client.pipeline()
        pipe.incr(redis_key)
        pipe.expire(redis_key, window_seconds + 1)
        count_raw, _ = pipe.execute()
        count = int(count_raw)

        allowed = count <= limit
        remaining = max(0, limit - count)
        return allowed, remaining, reset_seconds

    def _check_memory(
        self,
        key: str,
        limit: int,
        window_seconds: int,
        now: float,
    ) -> tuple[bool, int, int]:
        window_id = int(now // window_seconds)
        window_end = float((window_id + 1) * window_seconds)
        reset_seconds = max(1, int(math.ceil(window_end - now)))
        bucket_key = (key, window_id)

        with self._lock:
            # Opportunistically prune expired buckets to keep fallback memory bounded.
            if len(self._memory_buckets) > 1024:
                expired = [k for k, (_, exp) in self._memory_buckets.items() if exp <= now]
                for stale in expired:
                    self._memory_buckets.pop(stale, None)

            prev_count, _ = self._memory_buckets.get(bucket_key, (0, window_end + 1.0))
            new_count = prev_count + 1
            self._memory_buckets[bucket_key] = (new_count, window_end + 1.0)

        allowed = new_count <= limit
        remaining = max(0, limit - new_count)
        return allowed, remaining, reset_seconds

    def check(
        self,
        key: str,
        limit: int,
        window_seconds: int = 60,
    ) -> tuple[bool, int, int]:
        """
        Evaluate whether ``key`` is within ``limit`` requests per ``window_seconds``.

        Returns
        -------
        tuple[bool, int, int]
            ``(allowed, remaining, reset_seconds)``.
        """
        effective_window = max(1, int(window_seconds))
        if limit <= 0:
            return False, 0, effective_window

        now = time.time()
        client = self._get_redis()
        if client is not None:
            try:
                return self._check_redis(client, key, limit, effective_window, now)
            except (RedisError, OSError, ValueError) as exc:
                logger.warning(
                    "rate_limiter_redis_fallback",
                    key=key,
                    error=str(exc),
                )
                self._redis_retry_after = time.monotonic() + self._failure_cooldown_seconds

        return self._check_memory(key, limit, effective_window, now)

    def reset(self, key: str | None = None) -> None:
        """Clear in-memory buckets (primarily useful for deterministic unit tests)."""
        with self._lock:
            if key is None:
                self._memory_buckets.clear()
            else:
                for bucket in [b for b in self._memory_buckets if b[0] == key]:
                    self._memory_buckets.pop(bucket, None)


_default_rate_limiter: RateLimiter | None = None
_singleton_lock = threading.Lock()


def get_rate_limiter() -> RateLimiter:
    """Return the process-wide ``RateLimiter`` singleton."""
    global _default_rate_limiter
    if _default_rate_limiter is None:
        with _singleton_lock:
            if _default_rate_limiter is None:
                _default_rate_limiter = RateLimiter()
    return _default_rate_limiter
