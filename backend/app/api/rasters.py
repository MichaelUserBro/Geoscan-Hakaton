from fastapi import APIRouter, Request

from app.gis.metadata import RasterReadError
from app.models.rasters import (
    ErrorCode,
    RasterDetails,
    RasterListResponse,
    RasterStylesResponse,
)
from app.services.catalog import (
    RasterCatalog,
    RasterNotFoundError,
    UnsupportedRasterError,
)

router = APIRouter(prefix="/api/rasters", tags=["rasters"])


class APIError(Exception):
    def __init__(self, status_code: int, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code: ErrorCode = code
        self.message = message


def _get_catalog(request: Request) -> RasterCatalog:
    return request.app.state.catalog


@router.get("", response_model=RasterListResponse)
def list_rasters(request: Request) -> RasterListResponse:
    catalog = _get_catalog(request)
    return RasterListResponse(items=catalog.list_rasters())


@router.get("/{raster_id}", response_model=RasterDetails)
def get_raster_details(raster_id: str, request: Request) -> RasterDetails:
    catalog = _get_catalog(request)
    try:
        return catalog.get_details(raster_id)
    except RasterNotFoundError as exc:
        raise APIError(404, "RASTER_NOT_FOUND", str(exc)) from exc
    except RasterReadError as exc:
        raise APIError(422, "READ_FAILED", str(exc)) from exc


@router.get("/{raster_id}/styles", response_model=RasterStylesResponse)
def get_raster_styles(raster_id: str, request: Request) -> RasterStylesResponse:
    catalog = _get_catalog(request)
    try:
        return catalog.get_styles(raster_id)
    except RasterNotFoundError as exc:
        raise APIError(404, "RASTER_NOT_FOUND", str(exc)) from exc
    except UnsupportedRasterError as exc:
        raise APIError(422, "UNSUPPORTED_RASTER", str(exc)) from exc
    except RasterReadError as exc:
        raise APIError(422, "READ_FAILED", str(exc)) from exc