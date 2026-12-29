"""Small thread-safe TTL negative cache ("remembered failure" from SageThumbs 2K)."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Hashable

from . import limits


class NegativeCache:
    def __init__(self, maxsize: int = limits.NEG_CACHE_MAX, ttl: float = limits.NEG_CACHE_TTL):
        self._maxsize = maxsize
        self._ttl = ttl
        self._data: "OrderedDict[Hashable, tuple[float, str]]" = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, key: Hashable) -> str | None:
        """Return the cached error message if *key* is in the cache and still fresh."""
        now = time.monotonic()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            expire, error = item
            if expire < now:
                self._data.pop(key, None)
                return None
            return error

    def put(self, key: Hashable, error: str) -> None:
        with self._lock:
            self._data[key] = (time.monotonic() + self._ttl, error)
            self._data.move_to_end(key)
            while len(self._data) > self._maxsize:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


NEG_CACHE = NegativeCache()
