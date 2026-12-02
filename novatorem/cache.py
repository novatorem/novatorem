"""Thread-safe TTL micro-caching for tokens, tracks, and cover art."""

from __future__ import annotations

import threading
import time
from typing import Generic, Optional, TypeVar

from cachetools import TTLCache

K = TypeVar("K")
V = TypeVar("V")


class ThreadSafeTTLCache(Generic[K, V]):
    """Thread-safe wrapper around cachetools.TTLCache."""

    def __init__(self, maxsize: int = 128, ttl: float = 10.0) -> None:
        self._cache: TTLCache[K, V] = TTLCache(maxsize=maxsize, ttl=ttl)
        self._lock = threading.RLock()

    def get(self, key: K) -> Optional[V]:
        with self._lock:
            return self._cache.get(key)

    def set(self, key: K, value: V) -> None:
        with self._lock:
            self._cache[key] = value

    def delete(self, key: K) -> None:
        with self._lock:
            self._cache.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()


class ExpiringTokenStore:
    """Thread-safe store for OAuth tokens with per-entry expiry timestamps."""

    def __init__(self) -> None:
        self._tokens: dict[str, tuple[str, float]] = {}
        self._lock = threading.RLock()

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            entry = self._tokens.get(key)
            if entry is None:
                return None
            token, expires_at = entry
            if time.monotonic() >= expires_at:
                self._tokens.pop(key, None)
                return None
            return token

    def set(self, key: str, token: str, ttl_seconds: float) -> None:
        with self._lock:
            self._tokens[key] = (token, time.monotonic() + max(0.0, ttl_seconds))

    def invalidate(self, key: str) -> None:
        with self._lock:
            self._tokens.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._tokens.clear()


class FlagRegistry:
    """Thread-safe set tracking disabled capabilities (e.g., restricted APIs)."""

    def __init__(self) -> None:
        self._flags: set[str] = set()
        self._lock = threading.RLock()

    def mark(self, key: str) -> None:
        with self._lock:
            self._flags.add(key)

    def is_marked(self, key: str) -> bool:
        with self._lock:
            return key in self._flags

    def clear(self) -> None:
        with self._lock:
            self._flags.clear()
