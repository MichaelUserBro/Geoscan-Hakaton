from fastapi import APIRouter, Request

from app.models.metrics import MetricsResponse
from app.services.tiles import TileService

router = APIRouter(prefix="/api", tags=["metrics"])


@router.get("/metrics", response_model=MetricsResponse)
def get_metrics(request: Request) -> MetricsResponse:
    tile_service: TileService = request.app.state.tile_service
    return tile_service.metrics.snapshot(cache_bytes=tile_service.cache.current_bytes)