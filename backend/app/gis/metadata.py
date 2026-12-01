import math
from pathlib import Path
from typing import Optional

import numpy as np
import rasterio
from rasterio.enums import MaskFlags, Resampling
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
FULL_FALLBACK_PIXEL_LIMIT = 2_000_000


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


def _find_confirmed_alpha_band(
    src: rasterio.DatasetReader,
    color_interps: list[Optional[str]],
    warnings: list[str],
) -> Optional[int]:
    alpha_candidates = [
        idx for idx, ci in enumerate(color_interps, start=1) if ci == "alpha"
    ]
    if not alpha_candidates:
        return None

    has_alpha_mask_flag = any(
        MaskFlags.alpha in flags for flags in src.mask_flag_enums
    )
    if has_alpha_mask_flag:
        return alpha_candidates[0]

    warnings.append(
        f"Канал {alpha_candidates[0]} помечен как alpha в заголовке, но не подтверждён маской GDAL; "
        "используется как обычный канал данных."
    )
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


def _select_sample_shape(
    src: rasterio.DatasetReader,
    read_indexes: list[int],
) -> Optional[tuple[int, int]]:
    """Возвращает (out_h, out_w) для прямого bounded-чтения, либо None для оконного режима."""
    width, height = src.width, src.height
    ovr_lists = [src.overviews(idx) for idx in read_indexes]

    if all(ovr_lists):
        common = set(ovr_lists[0])
        for ovr in ovr_lists[1:]:
            common &= set(ovr)
        candidates = sorted(common) if common else sorted(ovr_lists[0])
        chosen = candidates[-1]
        for factor in candidates:
            if max(width // factor, height // factor) <= SAMPLE_MAX_DIM:
                chosen = factor
                break
        return max(1, height // chosen), max(1, width // chosen)

    if (width * height) <= DIRECT_SAMPLE_PIXEL_LIMIT:
        scale = min(1.0, SAMPLE_MAX_DIM / float(max(width, height)))
        return (
            max(1, int(round(height * scale))),
            max(1, int(round(width * scale))),
        )

    return None


def _build_valid_mask_for_band(
    band_arr: np.ndarray,
    base_valid: np.ndarray,
    nodata: Optional[float],
) -> np.ndarray:
    valid = base_valid.copy()
    if np.issubdtype(band_arr.dtype, np.floating):
        valid &= np.isfinite(band_arr)
    if nodata is not None and math.isfinite(nodata):
        valid &= band_arr != nodata
    return valid


def _alpha_valid_mask(alpha_arr: np.ndarray, alpha_nodata: Optional[float]) -> np.ndarray:
    valid = alpha_arr > 0
    if np.issubdtype(alpha_arr.dtype, np.floating):
        valid &= np.isfinite(alpha_arr)
    if alpha_nodata is not None and math.isfinite(alpha_nodata):
        valid &= alpha_arr != alpha_nodata
    return valid


def _stretch_from_values(
    valid: np.ndarray,
    band_idx: int,
    warnings: list[str],
) -> Optional[list[float]]:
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


def _extract_gdal_tag_fallback(src: rasterio.DatasetReader, band_idx: int) -> np.ndarray:
    tags = src.tags(band_idx)
    raw_min = tags.get("STATISTICS_MINIMUM")
    raw_max = tags.get("STATISTICS_MAXIMUM")
    if raw_min is not None and raw_max is not None:
        try:
            vmin, vmax = float(raw_min), float(raw_max)
            if math.isfinite(vmin) and math.isfinite(vmax):
                return np.array([vmin, vmax], dtype=np.float64)
        except ValueError:
            pass
    return np.empty(0, dtype=np.float64)


def _compute_stretches_batch(
    src: rasterio.DatasetReader,
    target_bands: list[int],
    nodata_map: dict[int, Optional[float]],
    alpha_band_index: Optional[int],
    warnings: list[str],
) -> dict[int, Optional[list[float]]]:
    if not target_bands:
        return {}

    read_indexes = list(target_bands)
    if alpha_band_index is not None:
        read_indexes.append(alpha_band_index)

    alpha_nodata = nodata_map.get(alpha_band_index) if alpha_band_index is not None else None
    has_external_mask = alpha_band_index is None and any(
        MaskFlags.per_dataset in flags and MaskFlags.alpha not in flags
        for flags in src.mask_flag_enums
    )

    sample_shape = _select_sample_shape(src, read_indexes)
    samples: dict[int, np.ndarray] = {}

    if sample_shape is not None:
        out_h, out_w = sample_shape
        arr = src.read(
            read_indexes,
            out_shape=(len(read_indexes), out_h, out_w),
            resampling=Resampling.nearest,
        )
        if alpha_band_index is not None:
            base_valid = _alpha_valid_mask(arr[-1], alpha_nodata)
        elif has_external_mask:
            ds_mask = src.dataset_mask(
                out_shape=(out_h, out_w),
                resampling=Resampling.nearest,
            )
            base_valid = ds_mask > 0
        else:
            base_valid = np.ones((out_h, out_w), dtype=bool)

        for pos, band_idx in enumerate(target_bands):
            band_arr = arr[pos]
            valid_mask = _build_valid_mask_for_band(
                band_arr, base_valid, nodata_map.get(band_idx)
            )
            vals = band_arr[valid_mask].astype(np.float64, copy=False)

            # Для небольших узких файлов (например 16547x82) проверяем целиком, чтобы не потерять тонкую полосу данных
            if (
                vals.size == 0
                and (src.width * src.height) <= FULL_FALLBACK_PIXEL_LIMIT
                and not src.overviews(band_idx)
            ):
                full_arr = src.read(band_idx, masked=True)
                comp = np.asarray(full_arr.compressed(), dtype=np.float64)
                vals = comp[np.isfinite(comp)]

            samples[band_idx] = vals
    else:
        # Крупный файл без overviews: читаем сетку малых окон без полной распаковки
        chunks: dict[int, list[np.ndarray]] = {idx: [] for idx in target_bands}
        for grid_n, win_size in ((6, 32), (12, 16)):
            row_starts = np.unique(
                np.linspace(0, max(0, src.height - win_size), grid_n, dtype=int)
            )
            col_starts = np.unique(
                np.linspace(0, max(0, src.width - win_size), grid_n, dtype=int)
            )
            for r in row_starts:
                h = min(win_size, src.height - int(r))
                for c in col_starts:
                    w = min(win_size, src.width - int(c))
                    win = Window(int(c), int(r), w, h)
                    arr = src.read(read_indexes, window=win)
                    if alpha_band_index is not None:
                        base_valid = _alpha_valid_mask(arr[-1], alpha_nodata)
                    elif has_external_mask:
                        base_valid = src.dataset_mask(window=win) > 0
                    else:
                        base_valid = np.ones((h, w), dtype=bool)

                    for pos, band_idx in enumerate(target_bands):
                        band_arr = arr[pos]
                        valid_mask = _build_valid_mask_for_band(
                            band_arr, base_valid, nodata_map.get(band_idx)
                        )
                        vals = band_arr[valid_mask].astype(np.float64, copy=False)
                        if vals.size > 0:
                            chunks[band_idx].append(vals)

            if all(chunks[idx] for idx in target_bands):
                break

        for band_idx in target_bands:
            if chunks[band_idx]:
                samples[band_idx] = np.concatenate(chunks[band_idx])
            else:
                samples[band_idx] = _extract_gdal_tag_fallback(src, band_idx)

    return {
        band_idx: _stretch_from_values(samples[band_idx], band_idx, warnings)
        for band_idx in target_bands
    }


def read_raster_bundle(
    path: Path,
    raster_id: str,
    revision: str,
    source: RasterSource = "original",
) -> tuple[RasterDetails, Optional[RasterStylesResponse], Optional[int]]:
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
                alpha_band_index = _find_confirmed_alpha_band(src, color_interps, warnings)

                has_colormap = False
                if band_count >= 1 and color_interps[0] == "palette":
                    try:
                        has_colormap = bool(src.colormap(1))
                    except ValueError:
                        has_colormap = False

                kind = classify_raster(
                    band_count,
                    color_interps,
                    has_colormap,
                    alpha_band_index=alpha_band_index,
                )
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
                nodata_map: dict[int, Optional[float]] = {}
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
                    nodata_map[idx] = nodata_val

                stretch_map: dict[int, Optional[list[float]]] = {}
                if is_ready and not (kind == "palette" and has_colormap):
                    need_stats: list[int] = []
                    for idx in range(1, band_count + 1):
                        if idx == alpha_band_index:
                            stretch_map[idx] = None
                            continue
                        dtype = src.dtypes[idx - 1]
                        ci = color_interps[idx - 1]
                        if (
                            kind in ("rgb", "rgba")
                            and ci in ("red", "green", "blue")
                            and dtype == "uint8"
                        ):
                            stretch_map[idx] = [0.0, 255.0]
                        else:
                            need_stats.append(idx)

                    if need_stats:
                        stretch_map.update(
                            _compute_stretches_batch(
                                src=src,
                                target_bands=need_stats,
                                nodata_map=nodata_map,
                                alpha_band_index=alpha_band_index,
                                warnings=warnings,
                            )
                        )

                bands: list[BandInfo] = []
                for idx in range(1, band_count + 1):
                    desc = src.descriptions[idx - 1]
                    unit = src.units[idx - 1]
                    bands.append(
                        BandInfo(
                            index=idx,
                            dtype=src.dtypes[idx - 1],
                            color_interp=color_interps[idx - 1],
                            description=desc if desc else None,
                            nodata=nodata_map[idx],
                            unit=unit if unit else None,
                            stretch=stretch_map.get(idx),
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
                    return details, None, alpha_band_index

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
                styles = build_styles(
                    details,
                    has_colormap=has_colormap,
                    alpha_band_index=alpha_band_index,
                )
                details = details.model_copy(
                    update={"default_style_id": styles.default_style_id}
                )
                return details, styles, alpha_band_index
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
    details, _, _ = read_raster_bundle(path, raster_id, revision, source=source)
    return details