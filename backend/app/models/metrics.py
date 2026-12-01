from typing import Optional

from pydantic import BaseModel, Field

from app.config import METRICS_MAX_SAMPLE_WINDOW


class MetricsResponse(BaseModel):
    uptime_s: float = Field(ge=0.0)
    tile_requests: int = Field(ge=0)
    tile_success: int = Field(ge=0)
    tile_errors: int = Field(ge=0)
    cache_hits: int = Field(ge=0)
    cache_misses: int = Field(ge=0)
    cache_bypass: int = Field(ge=0)
    cache_bytes: int = Field(ge=0)
    latency_p50_ms: Optional[float] = None
    latency_p95_ms: Optional[float] = None
    sample_count: int = Field(ge=0, le=METRICS_MAX_SAMPLE_WINDOW)