import struct
import zlib
from pathlib import Path
from typing import Literal, Optional

import numpy as np
import rasterio
from rasterio.errors import RasterioError
from rio_tiler.errors import TileOutsideBounds
from rio_tiler.io import Reader

from app.config import GDAL_CACHE_MAX_MB

RenderMode = Literal["rgb", "gray"]


class TileRenderError(Exception):
    """Ошибка чтения или рендера тайла из GeoTIFF."""


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def encode_rgba_png(rgba: np.ndarray) -> bytes:
    """Кодирует массив (H, W, 4) uint8 в стандартный 8-bit RGBA PNG."""
    if rgba.ndim != 3 or rgba.shape[2] != 4 or rgba.dtype != np.uint8:
        raise ValueError("Expected uint8 array with shape (H, W, 4).")

    height, width, _ = rgba.shape
    raw = np.empty((height, width * 4 + 1), dtype=np.uint8)
    raw[:, 0] = 0  # PNG filter type 0 (None)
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
    scaled = np.where(valid, (vals - lo) / (hi - lo), 0.0)
    scaled = np.clip(scaled, 0.0, 1.0)
    return np.rint(scaled * 255.0).astype(np.uint8)


def _alpha_to_uint8(alpha_band: np.ndarray, valid: np.ndarray) -> np.ndarray:
    if alpha_band.dtype == np.uint8:
        return np.where(valid, alpha_band, 0).astype(np.uint8)
    if alpha_band.dtype == np.uint16:
        return np.where(valid, alpha_band // 257, 0).astype(np.uint8)
    vals = alpha_band.astype(np.float32, copy=False)
    safe_vals = np.where(valid, vals, 0.0)
    scaled = np.clip(safe_vals, 0.0, 1.0) * 255.0
    return np.rint(scaled).astype(np.uint8)


def render_tile(
    path: Path,
    z: int,
    x: int,
    y: int,
    mode: RenderMode,
    bands: tuple[int, ...],
    alpha_band: Optional[int] = None,
    stretch: Optional[list[Optional[tuple[float, float]]]] = None,
    tilesize: int = 256,
) -> bytes:
    read_indexes = bands + ((alpha_band,) if alpha_band is not None else ())

    try:
        with rasterio.Env(GDAL_CACHEMAX=GDAL_CACHE_MAX_MB):
            with Reader(str(path)) as src:
                img = src.tile(x, y, z, tilesize=tilesize, indexes=read_indexes)
    except TileOutsideBounds:
        return TRANSPARENT_TILE_PNG
    except RasterioError as exc:
        raise TileRenderError("Не удалось прочитать блок растра для тайла.") from exc

    array = img.array
    raw_data = np.asarray(array.data)
    raw_mask = np.ma.getmaskarray(array)
    if raw_mask.ndim == 2:
        raw_mask = np.broadcast_to(raw_mask[None, :, :], raw_data.shape)

    data_bands = raw_data[: len(bands)]
    band_masked = raw_mask[: len(bands)]

    # Пиксель валиден, только если все выбранные каналы не замаскированы и конечны
    valid = ~np.any(band_masked, axis=0)
    for idx in range(len(bands)):
        band_arr = data_bands[idx]
        if np.issubdtype(band_arr.dtype, np.floating):
            valid &= np.isfinite(band_arr)

    if alpha_band is not None:
        raw_alpha = raw_data[len(bands)]
        alpha_masked = raw_mask[len(bands)]
        alpha_valid = valid & (~alpha_masked)
        if np.issubdtype(raw_alpha.dtype, np.floating):
            alpha_valid &= np.isfinite(raw_alpha)
        final_alpha = _alpha_to_uint8(raw_alpha, alpha_valid)
    else:
        final_alpha = np.where(valid, 255, 0).astype(np.uint8)

    if not np.any(final_alpha):
        return TRANSPARENT_TILE_PNG

    rgba = np.empty((tilesize, tilesize, 4), dtype=np.uint8)
    if mode == "rgb":
        for ch in range(3):
            st = stretch[ch] if stretch and ch < len(stretch) else None
            rgba[:, :, ch] = _scale_band_to_uint8(data_bands[ch], valid, st)
    else:
        st = stretch[0] if stretch else None
        gray = _scale_band_to_uint8(data_bands[0], valid, st)
        rgba[:, :, 0] = gray
        rgba[:, :, 1] = gray
        rgba[:, :, 2] = gray

    rgba[:, :, 3] = final_alpha
    return encode_rgba_png(rgba)