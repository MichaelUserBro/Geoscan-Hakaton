import threading
from typing import Optional

from app.config import MAX_CONCURRENT_RENDERS, RENDER_ACQUIRE_TIMEOUT_S
from app.gis.metadata import RasterReadError
from app.gis.renderer import RenderMode, TileRenderError, render_tile
from app.models.rasters import RasterDetails
from app.services.catalog import RasterCatalog


class UnsupportedRasterError(Exception):
    """Растр имеет статус unsupported."""


class StaleRevisionError(Exception):
    """Переданная ревизия не совпадает с актуальной."""


class InvalidTileError(Exception):
    """Некорректные координаты z/x/y."""


class InvalidStyleError(Exception):
    """Некорректный стиль или набор каналов."""


class TileBusyError(Exception):
    """Превышен лимит одновременных рендеров тайлов."""


def _parse_bands(bands_param: str, band_count: int) -> tuple[int, ...]:
    parts = [p.strip() for p in bands_param.split(",")]
    if not parts or any(not p.isdigit() for p in parts):
        raise InvalidStyleError("Параметр bands должен содержать целые номера каналов через запятую.")
    indexes = tuple(int(p) for p in parts)
    if any(idx < 1 or idx > band_count for idx in indexes):
        raise InvalidStyleError("Индекс канала выходит за пределы числа каналов растра.")
    return indexes


def _find_alpha_band(details: RasterDetails, selected: tuple[int, ...]) -> Optional[int]:
    if not details.bands:
        return None
    for b in details.bands:
        if b.color_interp == "alpha" and b.index not in selected:
            return b.index
    return None


def _resolve_style(
    details: RasterDetails,
    style: Optional[str],
    bands_param: Optional[str],
) -> tuple[RenderMode, tuple[int, ...], Optional[int]]:
    band_count = details.band_count or 0
    if band_count <= 0 or not details.bands:
        raise InvalidStyleError("У растра отсутствуют доступные каналы.")

    effective_style = style if style is not None else details.default_style_id
    if not effective_style:
        raise InvalidStyleError("Стиль не указан и у растра нет стиля по умолчанию.")

    # Ручной выбор каналов (?style=gray&bands=2 или ?style=rgb&bands=3,2,1)
    if bands_param is not None:
        if effective_style not in ("rgb", "gray"):
            raise InvalidStyleError("При передаче bands разрешены только стили rgb и gray.")
        indexes = _parse_bands(bands_param, band_count)
        expected_len = 3 if effective_style == "rgb" else 1
        if len(indexes) != expected_len:
            raise InvalidStyleError(
                f"Для стиля {effective_style} требуется ровно {expected_len} канал(а)."
            )
        alpha_band = _find_alpha_band(details, indexes)
        return effective_style, indexes, alpha_band

    # Пресеты базового B-03 (расширяется в B-04 через classifier/styles)
    if effective_style == "rgb":
        by_ci = {b.color_interp: b.index for b in details.bands if b.color_interp}
        if not {"red", "green", "blue"}.issubset(by_ci):
            raise InvalidStyleError("Стиль rgb недоступен для данного растра без явного bands.")
        indexes = (by_ci["red"], by_ci["green"], by_ci["blue"])
        alpha_band = _find_alpha_band(details, indexes)
        return "rgb", indexes, alpha_band

    if effective_style == "gray":
        non_alpha = [b.index for b in details.bands if b.color_interp != "alpha"]
        if not non_alpha:
            raise InvalidStyleError("Нет пригодного канала для стиля gray.")
        indexes = (non_alpha[0],)
        alpha_band = _find_alpha_band(details, indexes)
        return "gray", indexes, alpha_band

    raise InvalidStyleError("Неизвестный или неподдерживаемый стиль визуализации.")


def _validate_xyz(z: int, x: int, y: int, max_zoom: int) -> None:
    effective_max_z = min(max_zoom, 22)
    if z < 0 or z > effective_max_z:
        raise InvalidTileError(f"Уровень zoom должен быть в диапазоне 0..{effective_max_z}.")
    limit = 1 << z
    if x < 0 or x >= limit or y < 0 or y >= limit:
        raise InvalidTileError("Координаты x/y выходят за пределы уровня zoom.")


class TileService:
    def __init__(
        self,
        catalog: RasterCatalog,
        max_concurrent_renders: int = MAX_CONCURRENT_RENDERS,
        acquire_timeout_s: float = RENDER_ACQUIRE_TIMEOUT_S,
    ) -> None:
        self._catalog = catalog
        self._semaphore = threading.BoundedSemaphore(max(1, max_concurrent_renders))
        self._acquire_timeout_s = acquire_timeout_s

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
        entry = self._catalog.resolve(raster_id)
        if entry.details is None:
            raise RasterReadError(entry.read_error or "Метаданные растра нечитаемы.")

        details = entry.details
        if details.status != "ready":
            raise UnsupportedRasterError(
                details.error.message if details.error else "Растр не поддерживается."
            )

        if rev is not None and rev != details.revision:
            raise StaleRevisionError("Устаревшая ревизия растра.")

        max_zoom = details.max_zoom if details.max_zoom is not None else 0
        _validate_xyz(z, x, y, max_zoom)
        mode, band_indexes, alpha_band = _resolve_style(details, style, bands)

        stretch = None
        if details.bands:
            stretch_map = {
                b.index: (tuple(b.stretch) if b.stretch else None)
                for b in details.bands
            }
            stretch = [stretch_map.get(idx) for idx in band_indexes]

        acquired = self._semaphore.acquire(timeout=self._acquire_timeout_s)
        if not acquired:
            raise TileBusyError("Сервер занят генерацией других тайлов, повторите запрос.")

        try:
            return render_tile(
                path=entry.path,
                z=z,
                x=x,
                y=y,
                mode=mode,
                bands=band_indexes,
                alpha_band=alpha_band,
                stretch=stretch,
                tilesize=256,
            )
        finally:
            self._semaphore.release()