import math
from pathlib import Path
from typing import Optional

import rasterio
from rasterio.warp import transform_bounds

from app.models.rasters import (
    BandInfo,
    ErrorDetail,
    RasterDetails,
    RasterKind,
    RasterSource,
)

WEB_MERCATOR_MAX_LAT = 85.05112878
WEB_MERCATOR_ZOOM0_RES = 156543.03392804097  # м/пиксель для 256px на z=0
CONSERVATIVE_MAX_ZOOM = 18


class RasterReadError(Exception):
    """Ошибка чтения метаданных файла (повреждённый или нечитаемый TIFF)."""


def _classify_kind_and_style(
    band_count: int,
    color_interps: list[Optional[str]],
    has_colormap: bool,
) -> tuple[RasterKind, Optional[str]]:
    if band_count <= 0:
        return "unknown", None

    ci_set = {ci for ci in color_interps if ci}
    if {"red", "green", "blue"}.issubset(ci_set):
        if "alpha" in ci_set:
            return "rgba", "rgb"
        return "rgb", "rgb"

    if band_count == 1 and color_interps[0] == "palette" and has_colormap:
        return "palette", "palette"

    if band_count == 1:
        return "scalar", "gray"

    if band_count == 2 and "gray" in ci_set and "alpha" in ci_set:
        return "scalar", "gray"

    has_non_alpha = any(ci != "alpha" for ci in color_interps)
    return "multiband", ("gray" if has_non_alpha else None)


def _detect_is_cog(src: rasterio.DatasetReader) -> Optional[bool]:
    layout = src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT", "").upper()
    if layout == "COG":
        return True
    if not src.is_tiled:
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


def read_raster_metadata(
    path: Path,
    raster_id: str,
    revision: str,
    source: RasterSource = "original",
) -> RasterDetails:
    try:
        size_bytes = path.stat().st_size
    except OSError as exc:
        raise RasterReadError("Не удалось прочитать атрибуты файла.") from exc

    try:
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
                        warnings.append(f"Канал {idx}: не удалось интерпретировать nodata.")

                desc = src.descriptions[idx - 1]
                unit = src.units[idx - 1]
                bands.append(
                    BandInfo(
                        index=idx,
                        dtype=src.dtypes[idx - 1],
                        color_interp=color_interps[idx - 1],
                        description=desc if desc else None,
                        nodata=nodata_val,
                        unit=unit if unit else None,
                        stretch=None,
                    )
                )

            overviews = list(src.overviews(1)) if band_count >= 1 else []
            if band_count > 1:
                for idx in range(2, band_count + 1):
                    if list(src.overviews(idx)) != overviews:
                        warnings.append(
                            "Уровни overviews различаются между каналами; показаны уровни канала 1."
                        )
                        break

            block_shapes = [[int(r), int(c)] for r, c in src.block_shapes]
            compression = src.compression.name.lower() if src.compression else None
            is_cog = _detect_is_cog(src)
            crs_str = src.crs.to_string() if src.crs else None
            kind, default_style_id = _classify_kind_and_style(
                band_count, color_interps, has_colormap
            )

            unsupported_reason: Optional[str] = None
            bounds_wgs84: Optional[list[float]] = None
            if width is None or height is None or band_count <= 0:
                unsupported_reason = "Некорректные размеры растра или отсутствие каналов."
            else:
                bounds_wgs84, unsupported_reason = _check_georef_and_bounds(src, warnings)

            if unsupported_reason is not None:
                return RasterDetails(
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
                    is_tiled=bool(src.is_tiled),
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
                        message=unsupported_reason,
                    ),
                )

            assert bounds_wgs84 is not None and width is not None and height is not None
            max_zoom = _estimate_max_zoom(bounds_wgs84, width, height, warnings)

            return RasterDetails(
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
                is_tiled=bool(src.is_tiled),
                block_shapes=block_shapes,
                overviews=overviews,
                compression=compression,
                is_cog=is_cog,
                source=source,
                revision=revision,
                min_zoom=0,
                max_zoom=max_zoom,
                default_style_id=default_style_id,
                warnings=warnings,
                error=None,
            )
    except RasterReadError:
        raise
    except Exception as exc:
        raise RasterReadError("Не удалось прочитать метаданные GeoTIFF.") from exc