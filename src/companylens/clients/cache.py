"""Two-layer cache: in-memory with TTL and optional disk backing."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import diskcache  # type: ignore[import-untyped]


class InMemoryCache:
    """Asyncio-safe in-memory cache with TTL.

    Keys are (tool_name, args_hash) tuples. Expired entries are evicted from the whole store
    (at most once every ``sweep_interval_s``) on any read or write, not only when their own
    key is read again, so entries for companies nobody asks about again do not linger.
    """

    def __init__(self, ttl_seconds: int, sweep_interval_s: float = 60.0) -> None:
        self._ttl = ttl_seconds
        self._store: dict[tuple[str, str], tuple[Any, float]] = {}
        self._lock = asyncio.Lock()
        self._sweep_every = min(float(ttl_seconds), sweep_interval_s)
        self._next_sweep = time.monotonic() + self._sweep_every

    def __len__(self) -> int:
        """Number of stored entries, including any expired ones not yet swept."""
        return len(self._store)

    def _sweep(self, now: float) -> None:
        """Drop every expired entry, at most once per sweep interval. Call with the lock held."""
        if now < self._next_sweep:
            return
        self._next_sweep = now + self._sweep_every
        for key in [k for k, (_, expires_at) in self._store.items() if now > expires_at]:
            del self._store[key]

    async def get(self, key: tuple[str, str]) -> Any | None:
        """Return cached value or None if missing/expired."""
        async with self._lock:
            now = time.monotonic()
            self._sweep(now)
            entry = self._store.get(key)
            if entry is None:
                return None
            value, expires_at = entry
            if now > expires_at:
                del self._store[key]
                return None
            return value

    async def set(self, key: tuple[str, str], value: Any) -> None:
        """Store a value with TTL."""
        async with self._lock:
            now = time.monotonic()
            self._sweep(now)
            self._store[key] = (value, now + self._ttl)


class DiskCache:
    """Disk-backed cache using diskcache, intended for eval runs.

    Keys are (tool_name, args_hash) tuples.
    """

    def __init__(self, directory: str, ttl_seconds: int) -> None:
        self._ttl = ttl_seconds
        self._cache: diskcache.Cache = diskcache.Cache(directory)

    async def get(self, key: tuple[str, str]) -> Any | None:
        """Return cached value or None if missing/expired."""
        str_key = f"{key[0]}:{key[1]}"
        value = self._cache.get(str_key, default=None)
        return value  # diskcache handles TTL via expire parameter

    async def set(self, key: tuple[str, str], value: Any) -> None:
        """Store a value with TTL."""
        str_key = f"{key[0]}:{key[1]}"
        self._cache.set(str_key, value, expire=self._ttl)

    def close(self) -> None:
        """Close the underlying diskcache."""
        self._cache.close()


class CacheLayer:
    """Combined cache: check memory first, fall back to disk.

    Args:
        memory: In-memory cache (always used).
        disk: Optional disk cache (used during eval runs).
    """

    def __init__(self, memory: InMemoryCache, disk: DiskCache | None = None) -> None:
        self._memory = memory
        self._disk = disk

    async def get(self, key: tuple[str, str]) -> Any | None:
        """Return cached value from memory or disk, or None on miss."""
        value = await self._memory.get(key)
        if value is not None:
            return value
        if self._disk is not None:
            value = await self._disk.get(key)
            if value is not None:
                # Backfill memory from disk
                await self._memory.set(key, value)
                return value
        return None

    async def set(self, key: tuple[str, str], value: Any) -> None:
        """Store a value in both memory and disk (if configured)."""
        await self._memory.set(key, value)
        if self._disk is not None:
            await self._disk.set(key, value)
