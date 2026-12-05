"""
Thread-Safe S2-Cell Spatial & Weather TTL Cache.

Reduces latency to <1ms for repeated neighborhood queries (weather forecasts,
S2 cell aggregations, and scale simulations) without requiring external Redis.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Optional, Tuple


class S2SpatialCache:
    """Bounded LRU + TTL cache keyed by namespace and spatial/parameter key."""

    def __init__(self, max_entries: int = 4096, default_ttl_seconds: float = 900.0) -> None:
        self._max_entries = max(16, int(max_entries))
        self._default_ttl = max(1.0, float(default_ttl_seconds))
        self._lock = threading.Lock()
        self._store: OrderedDict[Tuple[str, str], Tuple[float, Any]] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def get(self, namespace: str, key: str) -> Optional[Any]:
        now = time.monotonic()
        full_key = (namespace, key)
        with self._lock:
            entry = self._store.get(full_key)
            if entry is None:
                self._misses += 1
                return None
            expires_at, value = entry
            if now >= expires_at:
                del self._store[full_key]
                self._misses += 1
                return None
            self._store.move_to_end(full_key)
            self._hits += 1
            return value

    def set(self, namespace: str, key: str, value: Any, ttl_seconds: Optional[float] = None) -> None:
        ttl = self._default_ttl if ttl_seconds is None else max(0.1, float(ttl_seconds))
        expires_at = time.monotonic() + ttl
        full_key = (namespace, key)
        with self._lock:
            if full_key in self._store:
                self._store.move_to_end(full_key)
            self._store[full_key] = (expires_at, value)
            while len(self._store) > self._max_entries:
                self._store.popitem(last=False)
                self._evictions += 1

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            total = self._hits + self._misses
            hit_rate = (self._hits / total * 100.0) if total > 0 else 0.0
            return {
                "entries": len(self._store),
                "max_entries": self._max_entries,
                "hits": self._hits,
                "misses": self._misses,
                "evictions": self._evictions,
                "hit_rate_pct": round(hit_rate, 2),
            }


_SPATIAL_CACHE: Optional[S2SpatialCache] = None


def get_spatial_cache() -> S2SpatialCache:
    global _SPATIAL_CACHE
    if _SPATIAL_CACHE is None:
        _SPATIAL_CACHE = S2SpatialCache()
    return _SPATIAL_CACHE
