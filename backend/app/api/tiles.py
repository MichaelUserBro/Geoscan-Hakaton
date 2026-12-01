from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from app.api.rasters import APIError
from app.gis.metadata import RasterReadError
from app.gis.renderer import TileRenderError
from app.services.catalog import RasterNotFoundError
from app.services.tiles import (
    InvalidStyleError,
    InvalidTileError,
    StaleRevisionError,
    TileBusyError,
    TileService,
    UnsupportedRasterError,
)

router = APIRouter(prefix="/api/rasters", tags=["tiles"])


def _get_tile_service(request: Request) -> TileService:
    return request.app.state.tile_service


@router.get("/{raster_id}/tiles/{z}/{x}/{y}.png")
def get_raster_tile(
    raster_id: str,
    z: int,
    x: int,
    y: int,
    request: Request,
    style: Optional[str] = Query(default=None),
    bands: Optional[str] = Query(default=None),
    rev: Optional[str] = Query(default=None),
) -> Response:
    tile_service = _get_tile_service(request)
    try:
        result = tile_service.get_tile_with_meta(
            raster_id=raster_id,
            z=z,
            x=x,
            y=y,
            style=style,
            bands=bands,
            rev=rev,
        )
    except RasterNotFoundError as exc:
        raise APIError(404, "RASTER_NOT_FOUND", str(exc)) from exc
    except UnsupportedRasterError as exc:
        raise APIError(422, "UNSUPPORTED_RASTER", str(exc)) from exc
    except StaleRevisionError as exc:
        raise APIError(409, "STALE_REVISION", str(exc)) from exc
    except InvalidTileError as exc:
        raise APIError(422, "INVALID_TILE", str(exc)) from exc
    except InvalidStyleError as exc:
        raise APIError(422, "INVALID_STYLE", str(exc)) from exc
    except TileBusyError as exc:
        raise APIError(503, "BUSY", str(exc)) from exc
    except (RasterReadError, TileRenderError) as exc:
        raise APIError(422, "READ_FAILED", str(exc)) from exc

    return Response(
        content=result.png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",
            "X-Cache": result.cache_status,
            "Server-Timing": f"tile;dur={result.duration_ms:.2f}",
        },
    )