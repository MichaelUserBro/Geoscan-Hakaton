import struct
import zlib
from pathlib import Path
from typing import Optional

import numpy as np
import rasterio
from rasterio.errors import RasterioError
from rio_tiler.errors import TileOutsideBounds
from rio_tiler.io import Reader

from app.config import GDAL_CACHE_MAX_MB
from app.models.rasters import ColormapName, StyleMode

from rasterio.enums import Resampling
from rasterio.transform import Affine, from_bounds
from rasterio.warp import reproject
from rio_tiler.utils import has_alpha_band

RenderMode = StyleMode


class TileRenderError(Exception):
    """Ошибка чтения или рендера тайла из GeoTIFF."""


def _build_lut(stops: list[tuple[float, tuple[int, int, int]]]) -> np.ndarray:
    positions = np.array([p for p, _ in stops], dtype=np.float64)
    grid = np.linspace(0.0, 1.0, 256, dtype=np.float64)
    lut = np.empty((256, 3), dtype=np.uint8)
    for ch in range(3):
        values = np.array([rgb[ch] for _, rgb in stops], dtype=np.float64)
        lut[:, ch] = np.rint(np.interp(grid, positions, values)).astype(np.uint8)
    return lut


COLORMAP_LUTS: dict[ColormapName, np.ndarray] = {
    "viridis": _build_lut(
        [
            (0.00, (68, 1, 84)),
            (0.14, (72, 40, 120)),
            (0.28, (62, 74, 137)),
            (0.42, (49, 104, 142)),
            (0.56, (38, 130, 142)),
            (0.70, (53, 183, 121)),
            (0.85, (144, 215, 67)),
            (1.00, (253, 231, 37)),
        ]
    ),
    "terrain": _build_lut(
        [
            (0.00, (51, 51, 153)),
            (0.15, (0, 152, 254)),
            (0.30, (0, 202, 105)),
            (0.50, (245, 244, 154)),
            (0.70, (169, 125, 84)),
            (0.85, (132, 92, 85)),
            (1.00, (255, 255, 255)),
        ]
    ),
    "inferno": _build_lut(
        [
            (0.00, (0, 0, 4)),
            (0.14, (40, 11, 84)),
            (0.28, (101, 21, 110)),
            (0.42, (159, 42, 99)),
            (0.56, (212, 72, 66)),
            (0.70, (245, 125, 21)),
            (0.85, (250, 193, 39)),
            (1.00, (252, 255, 164)),
        ]
    ),
}


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def encode_rgba_png(rgba: np.ndarray) -> bytes:
    """Кодирует массив (H, W, 4) uint8 в стандартный 8-bit RGBA PNG."""
    if rgba.ndim != 3 or rgba.shape[2] != 4 or rgba.dtype != np.uint8:
        raise ValueError("Expected uint8 array with shape (H, W, 4).")

    height, width, _ = rgba.shape
    raw = np.empty((height, width * 4 + 1), dtype=np.uint8)
    raw[:, 0] = 0
    raw[:, 1:] = rgba.reshape(height, width * 4)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    compressed = zlib.compress(raw.tobytes(), level=1)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


TRANSPARENT_TILE_PNG: bytes = encode_rgba_png(np.zeros((256, 256, 4), dtype=np.uint8))


def _default_stretch(dtype: np.dtype) -> tuple[float, float]:
    if dtype == np.uint8:
        return (0.0, 255.0)
    if dtype == np.uint16:
        return (0.0, 65535.0)
    if dtype == np.int16:
        return (-32768.0, 32767.0)
    return (0.0, 1.0)


def _scale_band_to_uint8(
    band: np.ndarray,
    valid: np.ndarray,
    stretch: Optional[tuple[float, float]],
) -> np.ndarray:
    if band.dtype == np.uint8 and stretch is None:
        return np.where(valid, band, 0).astype(np.uint8)

    lo, hi = stretch if stretch is not None else _default_stretch(band.dtype)
    if hi <= lo:
        return np.where(valid, 128, 0).astype(np.uint8)

    vals = band.astype(np.float32, copy=False)
    safe_vals = np.where(valid, vals, lo)
    scaled = np.clip((safe_vals - lo) / (hi - lo), 0.0, 1.0)
    out = np.rint(scaled * 255.0).astype(np.uint8)
    return np.where(valid, out, 0).astype(np.uint8)


def _alpha_to_uint8(alpha_band: np.ndarray, valid: np.ndarray) -> np.ndarray:
    if alpha_band.dtype == np.uint8:
        return np.where(valid, alpha_band, 0).astype(np.uint8)
    if alpha_band.dtype == np.uint16:
        return np.where(valid, alpha_band // 257, 0).astype(np.uint8)
    vals = alpha_band.astype(np.float32, copy=False)
    safe_vals = np.where(valid, vals, 0.0)
    scaled = np.clip(safe_vals, 0.0, 1.0) * 255.0
    return np.rint(scaled).astype(np.uint8)


def _palette_to_lut(cmap: dict[int, tuple[int, int, int, int]]) -> np.ndarray:
    lut = np.zeros((256, 4), dtype=np.uint8)
    for key, rgba_val in cmap.items():
        if 0 <= key <= 255:
            if len(rgba_val) == 4:
                lut[key] = rgba_val
            else:
                lut[key, :3] = rgba_val[:3]
                lut[key, 3] = 255
    return lut


def render_tile(
    path: Path,
    z: int,
    x: int,
    y: int,
    mode: RenderMode,
    bands: tuple[int, ...],
    alpha_band: Optional[int] = None,
    stretch: Optional[list[Optional[tuple[float, float]]]] = None,
    colormap: Optional[ColormapName] = None,
    tilesize: int = 256,
) -> bytes:
    read_indexes = bands + ((alpha_band,) if alpha_band is not None else ())
    palette_map: Optional[dict[int, tuple[int, int, int, int]]] = None
    band_nodatas: list[Optional[float]] = [None] * len(read_indexes)
    unconfirmed_alpha_footprint: Optional[np.ndarray] = None

    try:
        with rasterio.Env(GDAL_CACHEMAX=GDAL_CACHE_MAX_MB):
            with Reader(str(path)) as src:
                if mode == "palette":
                    try:
                        palette_map = src.dataset.colormap(bands[0])
                    except ValueError as exc:
                        raise TileRenderError("У растра отсутствует таблица палитры.") from exc
                band_nodatas = [src.dataset.nodatavals[idx - 1] for idx in read_indexes]
                img = src.tile(x, y, z, tilesize=tilesize, indexes=read_indexes)
                if alpha_band is None and has_alpha_band(src.dataset):
                    grid_h = min(src.dataset.height, 128)
                    grid_w = min(src.dataset.width, 128)
                    src_transform = src.dataset.transform * Affine.scale(
                        src.dataset.width / grid_w,
                        src.dataset.height / grid_h,
                    )
                    tb = src.tms.xy_bounds(x, y, z)
                    dst_transform = from_bounds(
                        tb.left, tb.bottom, tb.right, tb.top, tilesize, tilesize
                    )
                    footprint = np.zeros((tilesize, tilesize), dtype=np.uint8)
                    reproject(
                        source=np.full((grid_h, grid_w), 255, dtype=np.uint8),
                        destination=footprint,
                        src_transform=src_transform,
                        src_crs=src.dataset.crs,
                        dst_transform=dst_transform,
                        dst_crs="EPSG:3857",
                        dst_nodata=0,
                        resampling=Resampling.nearest,
                    )
                    unconfirmed_alpha_footprint = footprint > 0
    except TileOutsideBounds:
        return TRANSPARENT_TILE_PNG
    except TileRenderError:
        raise
    except RasterioError as exc:
        raise TileRenderError("Не удалось прочитать блок растра для тайла.") from exc

    array = img.array
    raw_data = np.asarray(array.data)
    raw_mask = np.ma.getmaskarray(array)
    if raw_mask.ndim == 2:
        raw_mask = np.broadcast_to(raw_mask[None, :, :], raw_data.shape)

    data_bands = raw_data[: len(bands)]
    band_masked = raw_mask[: len(bands)]

    if alpha_band is not None:
        raw_alpha = raw_data[len(bands)]
        alpha_valid = np.ones((tilesize, tilesize), dtype=bool)
        if np.issubdtype(raw_alpha.dtype, np.floating):
            alpha_valid &= np.isfinite(raw_alpha)
        alpha_nd = band_nodatas[len(bands)]
        if alpha_nd is not None and np.isfinite(float(alpha_nd)):
            alpha_valid &= raw_alpha != alpha_nd

        alpha_u8 = _alpha_to_uint8(raw_alpha, alpha_valid)
        valid = alpha_u8 > 0
        for idx in range(len(bands)):
            band_arr = data_bands[idx]
            if np.issubdtype(band_arr.dtype, np.floating):
                valid &= np.isfinite(band_arr)
            nd = band_nodatas[idx]
            if nd is not None and np.isfinite(float(nd)):
                valid &= band_arr != nd

        final_alpha = np.where(valid, alpha_u8, 0).astype(np.uint8)
    else:
        if unconfirmed_alpha_footprint is not None:
            valid = unconfirmed_alpha_footprint.copy()
        else:
            valid = ~np.any(band_masked, axis=0)
        for idx in range(len(bands)):
            band_arr = data_bands[idx]
            if np.issubdtype(band_arr.dtype, np.floating):
                valid &= np.isfinite(band_arr)
            nd = band_nodatas[idx]
            if nd is not None and np.isfinite(float(nd)):
                valid &= band_arr != nd
        final_alpha = np.where(valid, 255, 0).astype(np.uint8)

    if not np.any(final_alpha):
        return TRANSPARENT_TILE_PNG

    if mode == "palette":
        assert palette_map is not None
        lut = _palette_to_lut(palette_map)
        indices = np.where(valid, np.clip(data_bands[0], 0, 255), 0).astype(np.uint8)
        rgba = lut[indices].copy()
        combined_alpha = (
            (rgba[:, :, 3].astype(np.uint16) * final_alpha.astype(np.uint16)) // 255
        ).astype(np.uint8)
        rgba[:, :, 3] = np.where(valid, combined_alpha, 0).astype(np.uint8)
        if not np.any(rgba[:, :, 3]):
            return TRANSPARENT_TILE_PNG
        return encode_rgba_png(rgba)

    rgba = np.empty((tilesize, tilesize, 4), dtype=np.uint8)
    if mode == "rgb":
        for ch in range(3):
            st = stretch[ch] if stretch and ch < len(stretch) else None
            rgba[:, :, ch] = _scale_band_to_uint8(data_bands[ch], valid, st)
    elif mode == "color":
        st = stretch[0] if stretch else None
        scaled = _scale_band_to_uint8(data_bands[0], valid, st)
        lut = COLORMAP_LUTS[colormap or "viridis"]
        colored = lut[scaled]
        rgba[:, :, :3] = np.where(valid[:, :, None], colored, 0)
    else:
        st = stretch[0] if stretch else None
        gray = _scale_band_to_uint8(data_bands[0], valid, st)
        rgba[:, :, 0] = gray
        rgba[:, :, 1] = gray
        rgba[:, :, 2] = gray

    rgba[:, :, 3] = final_alpha
    return encode_rgba_png(rgba)