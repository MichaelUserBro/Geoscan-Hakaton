from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.rasters import APIError, router as rasters_router
from app.models.rasters import ErrorCode, ErrorDetail, ErrorResponse
from app.services.catalog import RasterCatalog

from app.api.tiles import router as tiles_router
from app.config import MAX_CONCURRENT_RENDERS, RENDER_ACQUIRE_TIMEOUT_S
from app.services.tiles import TileService


def _error_response(status_code: int, code: ErrorCode, message: str) -> JSONResponse:
    payload = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(status_code=status_code, content=payload.model_dump())


def create_app(
    original_dir: Optional[Path] = None,
    max_concurrent_renders: int = MAX_CONCURRENT_RENDERS,
    render_acquire_timeout_s: float = RENDER_ACQUIRE_TIMEOUT_S,
) -> FastAPI:
    app = FastAPI(
        title="GeoRaster API",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json",
    )

    catalog = RasterCatalog(original_dir=original_dir)
    app.state.catalog = catalog
    app.state.tile_service = TileService(
        catalog=catalog,
        max_concurrent_renders=max_concurrent_renders,
        acquire_timeout_s=render_acquire_timeout_s,
    )

    app.state.catalog = RasterCatalog(original_dir=original_dir)

    @app.exception_handler(APIError)
    async def handle_api_error(_request: Request, exc: APIError) -> JSONResponse:
        return _error_response(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, _exc: RequestValidationError
    ) -> JSONResponse:
        return _error_response(422, "INVALID_TILE", "Некорректные параметры запроса.")

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        if exc.status_code == 404:
            return _error_response(404, "RASTER_NOT_FOUND", "Ресурс не найден.")
        if exc.status_code == 503:
            return _error_response(503, "BUSY", "Сервер временно перегружен.")
        return _error_response(
            exc.status_code,
            "INTERNAL",
            "Ошибка обработки запроса.",
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, _exc: Exception) -> JSONResponse:
        return _error_response(500, "INTERNAL", "Внутренняя ошибка сервера.")

    @app.get("/api/health")
    def health() -> dict[str, object]:
        return {"status": "ok", "api_version": 1}

    app.include_router(rasters_router)
    app.include_router(tiles_router)
    return app


app = create_app()