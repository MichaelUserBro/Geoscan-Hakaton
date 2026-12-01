import threading
from collections import OrderedDict
from typing import Hashable, Optional


class TileCache:
    """Потокобезопасный bounded LRU-кеш тайлов с ограничением по объёму в байтах."""

    def __init__(self, max_bytes: int) -> None:
        self._max_bytes = max(0, int(max_bytes))
        self._lock = threading.Lock()
        self._store: OrderedDict[Hashable, bytes] = OrderedDict()
        self._current_bytes = 0

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    @property
    def current_bytes(self) -> int:
        with self._lock:
            return self._current_bytes

    @property
    def entry_count(self) -> int:
        with self._lock:
            return len(self._store)

    def get(self, key: Hashable) -> Optional[bytes]:
        if self._max_bytes <= 0:
            return None
        with self._lock:
            value = self._store.get(key)
            if value is None:
                return None
            self._store.move_to_end(key)
            return value

    def put(self, key: Hashable, value: bytes) -> bool:
        size = len(value)
        if self._max_bytes <= 0 or size > self._max_bytes:
            return False

        with self._lock:
            existing = self._store.pop(key, None)
            if existing is not None:
                self._current_bytes -= len(existing)

            while self._store and (self._current_bytes + size) > self._max_bytes:
                _, evicted = self._store.popitem(last=False)
                self._current_bytes -= len(evicted)

            self._store[key] = value
            self._current_bytes += size
            return True

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._current_bytes = 0

    def invalidate_raster(self, raster_id: str) -> int:
        """Удаляет все кешированные тайлы указанного raster_id (ключ начинается с raster_id)."""
        removed = 0
        with self._lock:
            stale_keys = [
                key
                for key in self._store
                if isinstance(key, tuple) and key and key[0] == raster_id
            ]
            for key in stale_keys:
                evicted = self._store.pop(key, None)
                if evicted is not None:
                    self._current_bytes -= len(evicted)
                    removed += 1
        return removed