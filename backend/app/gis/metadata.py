import math
from pathlib import Path
from typing import Optional

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.warp import transform_bounds
from rasterio.windows import Window

from app.config import GDAL_CACHE_MAX_MB
from app.gis.classifier import build_styles, classify_raster
from app.models.rasters import (
    BandInfo,
    ErrorDetail,
    RasterDetails,
    RasterSource,
    RasterStylesResponse,
)

WEB_MERCATOR_MAX_LAT = 85.05112878
WEB_MERCATOR_ZOOM0_RES = 156543.03392804097  # м/пиксель для 256px на z=0
CONSERVATIVE_MAX_ZOOM = 18
SAMPLE_MAX_DIM = 512
DIRECT_SAMPLE_PIXEL_LIMIT = 2048 * 2048


class RasterReadError(Exception):
    """Ошибка чтения метаданных файла (повреждённый или нечитаемый TIFF)."""


def _is_tiled(src: rasterio.DatasetReader) -> bool:
    block_shapes = src.block_shapes
    return len(set(block_shapes)) == 1 and block_shapes[0][1] != src.width


def _detect_is_cog(src: rasterio.DatasetReader, tiled: bool) -> Optional[bool]:
    layout = src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT", "").upper()
    if layout == "COG":
        return True
    if not tiled:
        return False
    return None


def _estimate_max_zoom(
    bounds_wgs84: list[float],
    width: int,
    height: int,
    warnings: list[str],
) -> int:
    try:
        min_x, min_y, max_x, max_y = transform_bounds(
            "EPSG:4326", "EPSG:3857", *bounds_wgs84, densify_pts=21
        )
        res_x = abs(max_x - min_x) / width
        res_y = abs(max_y - min_y) / height
        res = min(res_x, res_y)
        if not math.isfinite(res) or res <= 0:
            raise ValueError("Non-positive resolution")
        z = math.ceil(math.log2(WEB_MERCATOR_ZOOM0_RES / res))
        return max(0, min(22, int(z)))
    except Exception:
        warnings.append(
            f"Не удалось точно вычислить max_zoom; применён консервативный предел {CONSERVATIVE_MAX_ZOOM}."
        )
        return CONSERVATIVE_MAX_ZOOM


def _check_georef_and_bounds(
    src: rasterio.DatasetReader,
    warnings: list[str],
) -> tuple[Optional[list[float]], Optional[str]]:
    if src.crs is None:
        return None, "Отсутствует система координат (CRS)."

    det = src.transform.determinant
    if not math.isfinite(det) or abs(det) == 0.0:
        return None, "Некорректная affine-геопривязка растра."

    gcps, _ = src.gcps
    if src.transform.is_identity and (bool(gcps) or bool(src.rpcs)):
        return None, "Геопривязка через RPC/GCP без affine-трансформации не поддерживается."

    try:
        west, south, east, north = transform_bounds(
            src.crs, "EPSG:4326", *src.bounds, densify_pts=21
        )
    except Exception:
        return None, "Не удалось пересчитать границы растра в EPSG:4326."

    if not all(math.isfinite(v) for v in (west, south, east, north)):
        return None, "Границы растра содержат неконечные координаты."

    if west >= east or west < -180.0001 or east > 180.0001 or (east - west) > 360.0:
        return None, "Растр пересекает антимеридиан или имеет некорректную долготу."

    if south >= north:
        return None, "Некорректные широтные границы растра."

    if north <= -WEB_MERCATOR_MAX_LAT or south >= WEB_MERCATOR_MAX_LAT:
        return None, "Растр полностью находится вне допустимых широт Web Mercator."

    clamped_south = max(south, -WEB_MERCATOR_MAX_LAT)
    clamped_north = min(north, WEB_MERCATOR_MAX_LAT)
    if clamped_south != south or clamped_north != north:
        warnings.append(
            "Частичное полярное покрытие: границы ограничены допустимыми широтами Web Mercator."
        )

    clamped_west = max(west, -180.0)
    clamped_east = min(east, 180.0)
    return [clamped_west, clamped_south, clamped_east, clamped_north], None


def _extract_valid_values(masked_arr: np.ma.MaskedArray) -> np.ndarray:
    compressed = np.asarray(masked_arr.compressed(), dtype=np.float64)
    if compressed.size == 0:
        return compressed
    return compressed[np.isfinite(compressed)]


def _read_bounded_sample(src: rasterio.DatasetReader, band_idx: int) -> np.ndarray:
    width, height = src.width, src.height
    has_overviews = bool(src.overviews(band_idx))

    if has_overviews or (width * height) <= DIRECT_SAMPLE_PIXEL_LIMIT:
        scale = min(1.0, SAMPLE_MAX_DIM / float(max(width, height)))
        out_h = max(1, int(round(height * scale)))
        out_w = max(1, int(round(width * scale)))
        arr = src.read(
            band_idx,
            out_shape=(out_h, out_w),
            masked=True,
            resampling=Resampling.nearest,
        )
        return _extract_valid_values(arr)

    # Для больших файлов без overviews читаем сетку 8x8 малых окон (до 512x512 px суммарно)
    win_size = 64
    row_starts = np.linspace(0, max(0, height - win_size), 8, dtype=int)
    col_starts = np.linspace(0, max(0, width - win_size), 8, dtype=int)
    chunks: list[np.ndarray] = []

    for r in np.unique(row_starts):
        h = min(win_size, height - int(r))
        for c in np.unique(col_starts):
            w = min(win_size, width - int(c))
            arr = src.read(
                band_idx,
                window=Window(int(c), int(r), w, h),
                masked=True,
            )
            vals = _extract_valid_values(arr)
            if vals.size > 0:
                chunks.append(vals)

    if chunks:
        return np.concatenate(chunks)

    # Fallback при узкой валидной области, не попавшей в окна
    scale = min(1.0, 256.0 / float(max(width, height)))
    out_h = max(1, int(round(height * scale)))
    out_w = max(1, int(round(width * scale)))
    arr = src.read(
        band_idx,
        out_shape=(out_h, out_w),
        masked=True,
        resampling=Resampling.nearest,
    )
    return _extract_valid_values(arr)


def _compute_band_stretch(
    src: rasterio.DatasetReader,
    band_idx: int,
    warnings: list[str],
) -> Optional[list[float]]:
    valid = _read_bounded_sample(src, band_idx)
    if valid.size == 0:
        warnings.append(f"Канал {band_idx}: в выборке отсутствуют валидные пиксели.")
        return None

    p2, p98 = np.percentile(valid, [2.0, 98.0])
    lo, hi = float(p2), float(p98)
    if math.isfinite(lo) and math.isfinite(hi) and lo < hi:
        return [lo, hi]

    vmin, vmax = float(valid.min()), float(valid.max())
    if math.isfinite(vmin) and math.isfinite(vmax) and vmin < vmax:
        warnings.append(
            f"Канал {band_idx}: P2 == P98, для растяжки использован диапазон min/max."
        )
        return [vmin, vmax]

    const_val = float(valid[0])
    warnings.append(
        f"Канал {band_idx}: константное значение ({const_val:g}), применён нейтральный диапазон."
    )
    return [const_val - 1.0, const_val + 1.0]


def read_raster_bundle(
    path: Path,
    raster_id: str,
    revision: str,
    source: RasterSource = "original",
) -> tuple[RasterDetails, Optional[RasterStylesResponse]]:
    try:
        size_bytes = path.stat().st_size
    except OSError as exc:
        raise RasterReadError("Не удалось прочитать атрибуты файла.") from exc

    try:
        with rasterio.Env(GDAL_CACHEMAX=GDAL_CACHE_MAX_MB):
            with rasterio.open(path, "r") as src:
                warnings: list[str] = []
                width = src.width if src.width > 0 else None
                height = src.height if src.height > 0 else None
                band_count = src.count

                color_interps = [ci.name if ci else None for ci in src.colorinterp]
                has_colormap = False
                if band_count >= 1 and color_interps[0] == "palette":
                    try:
                        has_colormap = bool(src.colormap(1))
                    except ValueError:
                        has_colormap = False

                kind = classify_raster(band_count, color_interps, has_colormap)
                overviews = list(src.overviews(1)) if band_count >= 1 else []
                if band_count > 1:
                    for idx in range(2, band_count + 1):
                        if list(src.overviews(idx)) != overviews:
                            warnings.append(
                                "Уровни overviews различаются между каналами; показаны уровни канала 1."
                            )
                            break

                tiled = _is_tiled(src)
                block_shapes = [[int(r), int(c)] for r, c in src.block_shapes]
                compression = src.compression.name.lower() if src.compression else None
                is_cog = _detect_is_cog(src, tiled)
                crs_str = src.crs.to_string() if src.crs else None

                unsupported_reason: Optional[str] = None
                bounds_wgs84: Optional[list[float]] = None
                if width is None or height is None or band_count <= 0:
                    unsupported_reason = "Некорректные размеры растра или отсутствие каналов."
                else:
                    bounds_wgs84, unsupported_reason = _check_georef_and_bounds(
                        src, warnings
                    )

                is_ready = unsupported_reason is None
                bands: list[BandInfo] = []
                for idx in range(1, band_count + 1):
                    raw_nodata = src.nodatavals[idx - 1]
                    nodata_val: Optional[float] = None
                    if raw_nodata is not None:
                        try:
                            f_val = float(raw_nodata)
                            if math.isfinite(f_val):
                                nodata_val = f_val
                            else:
                                warnings.append(
                                    f"Канал {idx}: значение nodata не является конечным числом (NaN/Inf)."
                                )
                        except (TypeError, ValueError):
                            warnings.append(
                                f"Канал {idx}: не удалось интерпретировать nodata."
                            )

                    dtype = src.dtypes[idx - 1]
                    ci = color_interps[idx - 1]
                    stretch: Optional[list[float]] = None

                    if is_ready and ci != "alpha" and not (kind == "palette" and has_colormap):
                        if kind in ("rgb", "rgba") and ci in ("red", "green", "blue") and dtype == "uint8":
                            stretch = [0.0, 255.0]
                        else:
                            stretch = _compute_band_stretch(src, idx, warnings)

                    desc = src.descriptions[idx - 1]
                    unit = src.units[idx - 1]
                    bands.append(
                        BandInfo(
                            index=idx,
                            dtype=dtype,
                            color_interp=ci,
                            description=desc if desc else None,
                            nodata=nodata_val,
                            unit=unit if unit else None,
                            stretch=stretch,
                        )
                    )

                if not is_ready:
                    details = RasterDetails(
                        id=raster_id,
                        name=path.name,
                        status="unsupported",
                        kind=kind,
                        size_bytes=size_bytes,
                        width=width,
                        height=height,
                        band_count=band_count,
                        crs=crs_str,
                        bounds_wgs84=bounds_wgs84,
                        bands=bands,
                        is_tiled=tiled,
                        block_shapes=block_shapes,
                        overviews=overviews,
                        compression=compression,
                        is_cog=is_cog,
                        source=source,
                        revision=revision,
                        min_zoom=None,
                        max_zoom=None,
                        default_style_id=None,
                        warnings=warnings,
                        error=ErrorDetail(
                            code="UNSUPPORTED_RASTER",
                            message=unsupported_reason or "Растр не поддерживается.",
                        ),
                    )
                    return details, None

                assert bounds_wgs84 is not None and width is not None and height is not None
                max_zoom = _estimate_max_zoom(bounds_wgs84, width, height, warnings)

                details = RasterDetails(
                    id=raster_id,
                    name=path.name,
                    status="ready",
                    kind=kind,
                    size_bytes=size_bytes,
                    width=width,
                    height=height,
                    band_count=band_count,
                    crs=crs_str,
                    bounds_wgs84=bounds_wgs84,
                    bands=bands,
                    is_tiled=tiled,
                    block_shapes=block_shapes,
                    overviews=overviews,
                    compression=compression,
                    is_cog=is_cog,
                    source=source,
                    revision=revision,
                    min_zoom=0,
                    max_zoom=max_zoom,
                    default_style_id=None,
                    warnings=warnings,
                    error=None,
                )
                styles = build_styles(details, has_colormap=has_colormap)
                details = details.model_copy(
                    update={"default_style_id": styles.default_style_id}
                )
                return details, styles
    except RasterReadError:
        raise
    except Exception as exc:
        raise RasterReadError("Не удалось прочитать метаданные GeoTIFF.") from exc


def read_raster_metadata(
    path: Path,
    raster_id: str,
    revision: str,
    source: RasterSource = "original",
) -> RasterDetails:
    details, _ = read_raster_bundle(path, raster_id, revision, source=source)
    return details