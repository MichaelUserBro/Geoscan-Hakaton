import threading
import time
from dataclasses import dataclass
from typing import Optional

from app.config import (
    MAX_CONCURRENT_RENDERS,
    RENDER_ACQUIRE_TIMEOUT_S,
    RENDER_CONFIG_VERSION,
    TILE_CACHE_ENABLED,
    TILE_CACHE_MAX_BYTES,
)
from app.gis.metadata import RasterReadError
from app.gis.renderer import RenderMode, render_tile
from app.models.rasters import ColormapName, RasterDetails, RasterStylesResponse
from app.services.cache import TileCache
from app.services.catalog import RasterCatalog, UnsupportedRasterError
from app.services.metrics import CacheStatus, MetricsStore


class StaleRevisionError(Exception):
    """Переданная ревизия не совпадает с актуальной."""


class InvalidTileError(Exception):
    """Некорректные координаты z/x/y."""


class InvalidStyleError(Exception):
    """Некорректный стиль или набор каналов."""


class TileBusyError(Exception):
    """Превышен лимит одновременных рендеров тайлов."""


@dataclass(frozen=True)
class TileResult:
    png_bytes: bytes
    cache_status: CacheStatus
    duration_ms: float


def _parse_bands(bands_param: str, band_count: int) -> tuple[int, ...]:
    parts = [p.strip() for p in bands_param.split(",")]
    if not parts or any(not p.isdigit() for p in parts):
        raise InvalidStyleError(
            "Параметр bands должен содержать целые номера каналов через запятую."
        )
    indexes = tuple(int(p) for p in parts)
    if any(idx < 1 or idx > band_count for idx in indexes):
        raise InvalidStyleError("Индекс канала выходит за пределы числа каналов растра.")
    return indexes


def _select_alpha_band(
    confirmed_alpha_band: Optional[int],
    selected: tuple[int, ...],
) -> Optional[int]:
    if confirmed_alpha_band is None or confirmed_alpha_band in selected:
        return None
    return confirmed_alpha_band


def _resolve_style(
    details: RasterDetails,
    styles: RasterStylesResponse,
    style: Optional[str],
    bands_param: Optional[str],
    confirmed_alpha_band: Optional[int] = None,
) -> tuple[
    RenderMode,
    tuple[int, ...],
    Optional[int],
    Optional[list[Optional[tuple[float, float]]]],
    Optional[ColormapName],
]:
    band_count = details.band_count or 0
    if band_count <= 0 or not details.bands:
        raise InvalidStyleError("У растра отсутствуют доступные каналы.")

    effective_style = style if style is not None else styles.default_style_id
    if not effective_style:
        raise InvalidStyleError("Стиль не указан и у растра нет стиля по умолчанию.")

    if bands_param is not None:
        if not styles.allow_custom_bands:
            raise InvalidStyleError("Ручной выбор каналов недоступен для этого растра.")
        if effective_style not in ("rgb", "gray"):
            raise InvalidStyleError(
                "При передаче bands разрешены только стили rgb и gray."
            )
        indexes = _parse_bands(bands_param, band_count)
        expected_len = 3 if effective_style == "rgb" else 1
        if len(indexes) != expected_len:
            raise InvalidStyleError(
                f"Для стиля {effective_style} требуется ровно {expected_len} канал(а)."
            )

        if confirmed_alpha_band is not None and confirmed_alpha_band in indexes:
            raise InvalidStyleError(
                "Подтверждённый alpha-канал нельзя выбирать как канал данных."
            )

        band_map = {b.index: b for b in details.bands}
        stretch_list: list[Optional[tuple[float, float]]] = []
        for idx in indexes:
            b = band_map[idx]
            if b.dtype == "uint8" and b.stretch == [0.0, 255.0]:
                stretch_list.append(None)
            elif b.stretch is not None:
                stretch_list.append((b.stretch[0], b.stretch[1]))
            else:
                stretch_list.append(None)

        alpha_band = _select_alpha_band(confirmed_alpha_band, indexes)
        mode: RenderMode = "rgb" if effective_style == "rgb" else "gray"
        return mode, indexes, alpha_band, stretch_list, None

    preset = next((item for item in styles.items if item.id == effective_style), None)
    if preset is None:
        raise InvalidStyleError("Неизвестный или неподдерживаемый стиль визуализации.")

    indexes = tuple(preset.bands)
    stretch_list_preset: Optional[list[Optional[tuple[float, float]]]] = None
    if preset.stretch is not None:
        stretch_list_preset = [(pair[0], pair[1]) for pair in preset.stretch]

    alpha_band = _select_alpha_band(confirmed_alpha_band, indexes)
    return preset.mode, indexes, alpha_band, stretch_list_preset, preset.colormap


def _validate_xyz(z: int, x: int, y: int, max_zoom: int) -> None:
    effective_max_z = min(max_zoom, 22)
    if z < 0 or z > effective_max_z:
        raise InvalidTileError(
            f"Уровень zoom должен быть в диапазоне 0..{effective_max_z}."
        )
    limit = 1 << z
    if x < 0 or x >= limit or y < 0 or y >= limit:
        raise InvalidTileError("Координаты x/y выходят за пределы уровня zoom.")


class TileService:
    def __init__(
        self,
        catalog: RasterCatalog,
        cache: Optional[TileCache] = None,
        metrics: Optional[MetricsStore] = None,
        cache_enabled: bool = TILE_CACHE_ENABLED,
        max_concurrent_renders: int = MAX_CONCURRENT_RENDERS,
        acquire_timeout_s: float = RENDER_ACQUIRE_TIMEOUT_S,
        render_config_version: str = RENDER_CONFIG_VERSION,
    ) -> None:
        self._catalog = catalog
        self._cache = cache if cache is not None else TileCache(TILE_CACHE_MAX_BYTES)
        self._metrics = metrics if metrics is not None else MetricsStore()
        self._cache_enabled = bool(cache_enabled) and self._cache.max_bytes > 0
        self._semaphore = threading.BoundedSemaphore(max(1, max_concurrent_renders))
        self._acquire_timeout_s = acquire_timeout_s
        self._render_config_version = render_config_version

    @property
    def cache(self) -> TileCache:
        return self._cache

    @property
    def metrics(self) -> MetricsStore:
        return self._metrics

    def get_tile_with_meta(
        self,
        raster_id: str,
        z: int,
        x: int,
        y: int,
        style: Optional[str] = None,
        bands: Optional[str] = None,
        rev: Optional[str] = None,
    ) -> TileResult:
        t0 = time.perf_counter()
        try:
            entry = self._catalog.resolve(raster_id)
            if entry.details is None:
                raise RasterReadError(entry.read_error or "Метаданные растра нечитаемы.")

            details = entry.details
            if details.status != "ready" or entry.styles is None:
                raise UnsupportedRasterError(
                    details.error.message if details.error else "Растр не поддерживается."
                )

            if rev is not None and rev != details.revision:
                raise StaleRevisionError("Устаревшая ревизия растра.")

            max_zoom = details.max_zoom if details.max_zoom is not None else 0
            _validate_xyz(z, x, y, max_zoom)
            mode, band_indexes, alpha_band, stretch, colormap = _resolve_style(
                details,
                entry.styles,
                style,
                bands,
                confirmed_alpha_band=entry.alpha_band_index,
            )

            stretch_key = tuple(stretch) if stretch is not None else None
            cache_key = (
                raster_id,
                details.revision,
                z,
                x,
                y,
                mode,
                band_indexes,
                alpha_band,
                colormap,
                stretch_key,
                self._render_config_version,
            )

            if self._cache_enabled:
                cached_png = self._cache.get(cache_key)
                if cached_png is not None:
                    dur_ms = (time.perf_counter() - t0) * 1000.0
                    self._metrics.record_success("HIT", dur_ms)
                    return TileResult(
                        png_bytes=cached_png,
                        cache_status="HIT",
                        duration_ms=dur_ms,
                    )

            acquired = self._semaphore.acquire(timeout=self._acquire_timeout_s)
            if not acquired:
                raise TileBusyError(
                    "Сервер занят генерацией других тайлов, повторите запрос."
                )

            try:
                png_bytes = render_tile(
                    path=entry.path,
                    z=z,
                    x=x,
                    y=y,
                    mode=mode,
                    bands=band_indexes,
                    alpha_band=alpha_band,
                    stretch=stretch,
                    colormap=colormap,
                    tilesize=256,
                )
            finally:
                self._semaphore.release()

            cache_status: CacheStatus = "BYPASS"
            if self._cache_enabled:
                self._cache.put(cache_key, png_bytes)
                cache_status = "MISS"

            dur_ms = (time.perf_counter() - t0) * 1000.0
            self._metrics.record_success(cache_status, dur_ms)
            return TileResult(
                png_bytes=png_bytes,
                cache_status=cache_status,
                duration_ms=dur_ms,
            )
        except Exception:
            self._metrics.record_error()
            raise

    def get_tile(
        self,
        raster_id: str,
        z: int,
        x: int,
        y: int,
        style: Optional[str] = None,
        bands: Optional[str] = None,
        rev: Optional[str] = None,
    ) -> bytes:
        return self.get_tile_with_meta(
            raster_id=raster_id,
            z=z,
            x=x,
            y=y,
            style=style,
            bands=bands,
            rev=rev,
        ).png_bytes