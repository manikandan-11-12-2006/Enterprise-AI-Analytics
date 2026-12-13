"""Thread-safe, bounded sliding-window rate limiter using collections.deque and threading.RLock.

Note: In-memory rate limiting is process-local and intended for a single-worker POC.
Multi-worker or distributed deployments require an external shared store.
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any


def _parse_int_env(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class RateLimitConfig:
    """Rate-limiting, trusted-proxy, and request-size configuration."""

    auth_rate_limit: int = 20
    auth_rate_window_seconds: int = 60
    user_rate_limit: int = 30
    ip_api_rate_limit: int = 60
    api_rate_window_seconds: int = 60
    max_request_body_bytes: int = 65536
    max_rate_limit_buckets: int = 10000
    trust_proxy_headers: bool = False
    trusted_proxy_ips: frozenset[str] = field(default_factory=frozenset)


def load_rate_limit_config() -> RateLimitConfig:
    """Load rate-limit and payload-size settings from environment variables."""
    raw_proxies = os.getenv("TRUSTED_PROXY_IPS", "")
    trusted = frozenset(p.strip() for p in raw_proxies.split(",") if p.strip())
    return RateLimitConfig(
        auth_rate_limit=_parse_int_env("AUTH_RATE_LIMIT", 20),
        auth_rate_window_seconds=_parse_int_env("AUTH_RATE_WINDOW_SECONDS", 60),
        user_rate_limit=_parse_int_env("USER_RATE_LIMIT", 30),
        ip_api_rate_limit=_parse_int_env("IP_API_RATE_LIMIT", 60),
        api_rate_window_seconds=_parse_int_env("API_RATE_WINDOW_SECONDS", 60),
        max_request_body_bytes=_parse_int_env("MAX_REQUEST_BODY_BYTES", 65536, minimum=1024),
        max_rate_limit_buckets=_parse_int_env("MAX_RATE_LIMIT_BUCKETS", 10000, minimum=10),
        trust_proxy_headers=_parse_bool_env("TRUST_PROXY_HEADERS", default=False),
        trusted_proxy_ips=trusted,
    )


def resolve_client_ip(request: Any, config: RateLimitConfig) -> str:
    """Resolve direct socket IP; trust forwarded headers only from explicitly configured proxies."""
    client = getattr(request, "client", None)
    socket_ip = str(getattr(client, "host", "") or "").strip() or "unknown"

    if not config.trust_proxy_headers or socket_ip not in config.trusted_proxy_ips:
        return socket_ip

    headers = getattr(request, "headers", {}) or {}
    xff = str(headers.get("x-forwarded-for", "") or "").strip()
    if xff:
        first_hop = xff.split(",", 1)[0].strip()
        if first_hop:
            return first_hop
    x_real = str(headers.get("x-real-ip", "") or "").strip()
    if x_real:
        return x_real
    return socket_ip


class SlidingWindowRateLimiter:
    """Process-local thread-safe sliding-window rate limiter with bounded bucket memory."""

    def __init__(self, max_buckets: int = 10000) -> None:
        self._lock = threading.RLock()
        self._buckets: dict[str, deque[float]] = {}
        self._max_buckets = max(10, int(max_buckets))

    @property
    def bucket_count(self) -> int:
        with self._lock:
            return len(self._buckets)

    def _evict_if_needed(self, cutoff_default: float) -> None:
        # Remove empty or expired buckets first.
        stale_keys = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff_default]
        for k in stale_keys:
            del self._buckets[k]

        # If still at capacity, evict oldest-activity buckets to bound memory.
        while len(self._buckets) >= self._max_buckets:
            oldest_key = min(
                self._buckets.keys(),
                key=lambda k: self._buckets[k][-1] if self._buckets[k] else 0.0,
            )
            del self._buckets[oldest_key]

    def allow(
        self,
        key: str,
        limit: int,
        window_seconds: int,
        now: float | None = None,
    ) -> tuple[bool, int]:
        """Record a hit if under `limit` within `window_seconds`; return (allowed, retry_after)."""
        current = float(now if now is not None else time.monotonic())
        cutoff = current - max(1, int(window_seconds))

        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self._max_buckets:
                    self._evict_if_needed(cutoff)
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                oldest = bucket[0]
                retry_after = max(1, int(math.ceil((oldest + window_seconds) - current)))
                return False, retry_after

            bucket.append(current)
            return True, 0
