import math
import threading
import time
from collections import deque
from typing import Literal, Optional

from app.config import METRICS_SAMPLE_WINDOW
from app.config import METRICS_MAX_SAMPLE_WINDOW
from app.models.metrics import MetricsResponse

CacheStatus = Literal["HIT", "MISS", "BYPASS"]


def _nearest_rank(sorted_vals: list[float], percentile: float) -> float:
    idx = max(
        0,
        min(
            len(sorted_vals) - 1,
            math.ceil((percentile / 100.0) * len(sorted_vals)) - 1,
        ),
    )
    return round(sorted_vals[idx], 2)


class MetricsStore:
    def __init__(self, window_size: int = METRICS_SAMPLE_WINDOW) -> None:
        self._started_at = time.monotonic()
        self._lock = threading.Lock()
        self._tile_requests = 0
        self._tile_success = 0
        self._tile_errors = 0
        self._cache_hits = 0
        self._cache_misses = 0
        self._cache_bypass = 0
        clamped_window = max(1, min(METRICS_MAX_SAMPLE_WINDOW, int(window_size)))
        self._latencies_ms: deque[float] = deque(maxlen=clamped_window)

    def record_success(self, cache_status: CacheStatus, latency_ms: float) -> None:
        with self._lock:
            self._tile_requests += 1
            self._tile_success += 1
            if cache_status == "HIT":
                self._cache_hits += 1
            elif cache_status == "MISS":
                self._cache_misses += 1
            else:
                self._cache_bypass += 1
            self._latencies_ms.append(max(0.0, float(latency_ms)))

    def record_error(self) -> None:
        with self._lock:
            self._tile_requests += 1
            self._tile_errors += 1

    def snapshot(self, cache_bytes: int) -> MetricsResponse:
        with self._lock:
            samples = list(self._latencies_ms)
            tile_requests = self._tile_requests
            tile_success = self._tile_success
            tile_errors = self._tile_errors
            cache_hits = self._cache_hits
            cache_misses = self._cache_misses
            cache_bypass = self._cache_bypass

        sample_count = len(samples)
        p50: Optional[float] = None
        p95: Optional[float] = None
        if sample_count > 0:
            sorted_samples = sorted(samples)
            p50 = _nearest_rank(sorted_samples, 50.0)
            p95 = _nearest_rank(sorted_samples, 95.0)

        uptime_s = round(max(0.0, time.monotonic() - self._started_at), 2)
        return MetricsResponse(
            uptime_s=uptime_s,
            tile_requests=tile_requests,
            tile_success=tile_success,
            tile_errors=tile_errors,
            cache_hits=cache_hits,
            cache_misses=cache_misses,
            cache_bypass=cache_bypass,
            cache_bytes=max(0, int(cache_bytes)),
            latency_p50_ms=p50,
            latency_p95_ms=p95,
            sample_count=sample_count,
        )