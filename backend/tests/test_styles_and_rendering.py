import math
from pathlib import Path

import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from rasterio.enums import ColorInterp
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds

from app.main import create_app


def _lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 1 << z
    x = int((lon + 180.0) / 360.0 * n)
    lat_rad = math.radians(lat)
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return x, y


def _decode_png(png_bytes: bytes) -> np.ndarray:
    with MemoryFile(png_bytes) as mem:
        with mem.open() as ds:
            assert (ds.width, ds.height, ds.count) == (256, 256, 4)
            return ds.read()


def test_t05_scalar_float32_fixed_stretch_no_seams_and_nodata_nan_transparent(
    data_dir: Path,
) -> None:
    # Два смежных тайла на z=4: граница долготы 0.0 между x=7 и x=8
    path = data_dir / "dem_seam.tif"
    width, height = 256, 128
    transform = from_bounds(-10.0, 45.0, 10.0, 55.0, width, height)

    row = np.linspace(100.0, 500.0, height, dtype=np.float32)[:, None]
    band = np.repeat(row, width, axis=1)
    band[:24, :] = -9999.0  # NoData в верхней полосе
    band[-24:, :] = np.nan  # NaN в нижней полосе

    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
        nodata=-9999.0,
    ) as dst:
        dst.write(band, 1)
        dst.colorinterp = (ColorInterp.gray,)

    client = TestClient(create_app(original_dir=data_dir))
    item = client.get("/api/rasters").json()["items"][0]
    raster_id = item["id"]

    styles_resp = client.get(f"/api/rasters/{raster_id}/styles")
    assert styles_resp.status_code == 200
    styles = styles_resp.json()
    assert styles["default_style_id"] == "gray"
    assert styles["revision"] == item["revision"]
    assert styles["allow_custom_bands"] is True
    assert [s["id"] for s in styles["items"]] == ["gray", "viridis", "terrain", "inferno"]
    viridis = next(s for s in styles["items"] if s["id"] == "viridis")
    assert viridis["legend"]["min"] < viridis["legend"]["max"]

    # Соседние тайлы z=4: x=7 (левее 0°) и x=8 (правее 0°), одинаковый y
    _, y = _lonlat_to_tile(0.0, 50.0, 4)
    left = _decode_png(
        client.get(f"/api/rasters/{raster_id}/tiles/4/7/{y}.png?style=gray").content
    )
    right = _decode_png(
        client.get(f"/api/rasters/{raster_id}/tiles/4/8/{y}.png?style=gray").content
    )

    # Полосы NoData и NaN должны быть прозрачными, центр — непрозрачным
    assert (left[3] == 0).any() and (left[3] == 255).any()
    assert (right[3] == 0).any() and (right[3] == 255).any()

    # Проверка отсутствия шва: правый край тайла 7 и левый край тайла 8 совпадают по яркости
    seam_rows = (left[3, :, -1] == 255) & (right[3, :, 0] == 255)
    assert seam_rows.any()
    assert np.array_equal(left[0, seam_rows, -1], right[0, seam_rows, 0])

    # Цветовая шкала viridis даёт цветной RGB (R != G или G != B)
    colored = _decode_png(
        client.get(f"/api/rasters/{raster_id}/tiles/4/7/{y}.png?style=viridis").content
    )
    opaque = colored[3] == 255
    assert opaque.any()
    assert not np.array_equal(colored[0][opaque], colored[2][opaque])


def test_t06_partial_rgba_alpha_and_multiband_4_without_alpha(data_dir: Path) -> None:
    # 1. RGBA uint8 с частичной прозрачностью (alpha = 128 в левой части, 0 в правой)
    rgba_path = data_dir / "partial_rgba.tif"
    transform = from_bounds(30.0, 59.0, 30.1, 59.1, 32, 32)
    rgba_data = np.zeros((4, 32, 32), dtype=np.uint8)
    rgba_data[0] = 220
    rgba_data[1] = 110
    rgba_data[2] = 40
    rgba_data[3, :, :16] = 128
    rgba_data[3, :, 16:] = 0

    with rasterio.open(
        rgba_path,
        "w",
        driver="GTiff",
        height=32,
        width=32,
        count=4,
        dtype="uint8",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(rgba_data)
        dst.colorinterp = (
            ColorInterp.red,
            ColorInterp.green,
            ColorInterp.blue,
            ColorInterp.alpha,
        )

    # 2. 4-канальный uint16 multiband БЕЗ alpha-метаданных, где 4-й канал целиком = 0
    multi_path = data_dir / "multi_4bands.tif"
    multi_data = np.zeros((4, 32, 32), dtype=np.uint16)
    multi_data[0] = np.linspace(1000, 5000, 32 * 32, dtype=np.uint16).reshape(32, 32)
    multi_data[1] = np.linspace(2000, 6000, 32 * 32, dtype=np.uint16).reshape(32, 32)
    multi_data[2] = np.linspace(3000, 7000, 32 * 32, dtype=np.uint16).reshape(32, 32)
    multi_data[3] = 0  # Не должен превращаться в маску!

    with rasterio.open(
        multi_path,
        "w",
        driver="GTiff",
        height=32,
        width=32,
        count=4,
        dtype="uint16",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(multi_data)
        dst.colorinterp = (
            ColorInterp.undefined,
            ColorInterp.undefined,
            ColorInterp.undefined,
            ColorInterp.undefined,
        )

    client = TestClient(create_app(original_dir=data_dir))
    items = {i["name"]: i for i in client.get("/api/rasters").json()["items"]}

    # Проверка частичной alpha в RGBA
    rgba_id = items["partial_rgba.tif"]["id"]
    assert items["partial_rgba.tif"]["kind"] == "rgba"
    z = client.get(f"/api/rasters/{rgba_id}").json()["max_zoom"]
    x, y = _lonlat_to_tile(30.05, 59.05, z)

    rgba_resp = client.get(f"/api/rasters/{rgba_id}/tiles/{z}/{x}/{y}.png?style=rgb")
    assert rgba_resp.status_code == 200
    rgba_arr = _decode_png(rgba_resp.content)
    assert (rgba_arr[3] == 128).any()
    assert (rgba_arr[3] == 0).any()

    multi_id = items["multi_4bands.tif"]["id"]
    assert items["multi_4bands.tif"]["kind"] == "multiband"
    assert items["multi_4bands.tif"]["default_style_id"] == "gray"
    multi_resp = client.get(
        f"/api/rasters/{multi_id}/tiles/{z}/{x}/{y}.png?style=rgb&bands=1,2,3"
    )
    assert multi_resp.status_code == 200
    multi_arr = _decode_png(multi_resp.content)
    assert (multi_arr[3] == 255).any()

    for bad_query in ("style=gray&bands=4", "style=rgb&bands=1,2,4"):
        bad_alpha_resp = client.get(
            f"/api/rasters/{rgba_id}/tiles/{z}/{x}/{y}.png?{bad_query}"
        )
        assert bad_alpha_resp.status_code == 422
        assert bad_alpha_resp.json()["error"]["code"] == "INVALID_STYLE"


def test_t07_custom_bands_validation_and_constant_all_invalid_palette(
    data_dir: Path,
) -> None:
    transform = from_bounds(30.0, 59.0, 30.1, 59.1, 32, 32)

    # 1. Multiband 4 канала для проверки ручного выбора каналов
    multi_path = data_dir / "custom_bands.tif"
    data = np.zeros((4, 32, 32), dtype=np.uint16)
    data[0] = np.linspace(100, 1000, 32 * 32, dtype=np.uint16).reshape(32, 32)
    data[1] = np.linspace(1000, 100, 32 * 32, dtype=np.uint16).reshape(32, 32)
    data[2] = 500
    data[3] = np.linspace(2000, 4000, 32 * 32, dtype=np.uint16).reshape(32, 32)
    with rasterio.open(
        multi_path,
        "w",
        driver="GTiff",
        height=32,
        width=32,
        count=4,
        dtype="uint16",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(data)
        dst.colorinterp = (ColorInterp.undefined,) * 4

    # 2. Полностью невалидный растр (все пиксели = nodata)
    empty_path = data_dir / "all_nodata.tif"
    with rasterio.open(
        empty_path,
        "w",
        driver="GTiff",
        height=16,
        width=16,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
        nodata=-9999.0,
    ) as dst:
        dst.write(np.full((1, 16, 16), -9999.0, dtype=np.float32))

    # 3. Palette растр с таблицей цветов
    pal_path = data_dir / "palette.tif"
    with rasterio.open(
        pal_path,
        "w",
        driver="GTiff",
        height=32,
        width=32,
        count=1,
        dtype="uint8",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(np.full((1, 32, 32), 2, dtype=np.uint8))
        dst.colorinterp = (ColorInterp.palette,)
        dst.write_colormap(1, {0: (0, 0, 0, 0), 2: (10, 200, 30, 255)})

    client = TestClient(create_app(original_dir=data_dir))
    items = {i["name"]: i for i in client.get("/api/rasters").json()["items"]}

    mid = items["custom_bands.tif"]["id"]
    z = client.get(f"/api/rasters/{mid}").json()["max_zoom"]
    x, y = _lonlat_to_tile(30.05, 59.05, z)

    # Ручной выбор bands: валидные и невалидные комбинации
    mid = items["custom_bands.tif"]["id"]
    ok_gray = client.get(f"/api/rasters/{mid}/tiles/{z}/{x}/{y}.png?style=gray&bands=4")
    assert ok_gray.status_code == 200
    assert (_decode_png(ok_gray.content)[3] == 255).any()

    ok_rgb = client.get(f"/api/rasters/{mid}/tiles/{z}/{x}/{y}.png?style=rgb&bands=3,2,1")
    assert ok_rgb.status_code == 200
    rgb_arr = _decode_png(ok_rgb.content)
    # Канал 3 константный -> должен маппиться в нейтральный серый 128 в красном канале PNG
    opaque = rgb_arr[3] == 255
    assert opaque.any()
    assert int(rgb_arr[0][opaque][0]) == 128

    for query in (
        "style=rgb&bands=1,2",
        "style=gray&bands=1,2",
        "style=rgb&bands=1,2,99",
        "style=viridis&bands=1",
        "style=ndvi",
    ):
        bad = client.get(f"/api/rasters/{mid}/tiles/{z}/{x}/{y}.png?{query}")
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "INVALID_STYLE"

    # Полностью невалидный растр -> 200 с пустыми styles, запрос без style -> 422 INVALID_STYLE
    eid = items["all_nodata.tif"]["id"]
    e_styles = client.get(f"/api/rasters/{eid}/styles")
    assert e_styles.status_code == 200
    assert e_styles.json()["items"] == []
    assert e_styles.json()["default_style_id"] is None
    assert e_styles.json()["allow_custom_bands"] is False
    e_tile = client.get(f"/api/rasters/{eid}/tiles/0/0/0.png")
    assert e_tile.status_code == 422
    assert e_tile.json()["error"]["code"] == "INVALID_STYLE"

    # Palette -> точные цвета из color table, custom bands запрещён
    pid = items["palette.tif"]["id"]
    p_styles = client.get(f"/api/rasters/{pid}/styles").json()
    assert p_styles["default_style_id"] == "palette"
    assert p_styles["allow_custom_bands"] is False
    p_arr = _decode_png(
        client.get(f"/api/rasters/{pid}/tiles/{z}/{x}/{y}.png?style=palette").content
    )
    p_opaque = p_arr[3] == 255
    assert p_opaque.any()
    assert (int(p_arr[0][p_opaque][0]), int(p_arr[1][p_opaque][0]), int(p_arr[2][p_opaque][0])) == (10, 200, 30)
    assert client.get(f"/api/rasters/{pid}/tiles/{z}/{x}/{y}.png?style=gray&bands=1").status_code == 422

def test_t06_unconfirmed_alpha_header_treated_as_data_band(data_dir: Path) -> None:
    path = data_dir / "multi_fake_alpha.tif"
    transform = from_bounds(30.0, 59.0, 30.1, 59.1, 32, 32)
    data = np.zeros((6, 32, 32), dtype=np.uint16)
    for idx in range(5):
        data[idx] = np.linspace(
            4000 + idx * 500, 40000, 32 * 32, dtype=np.uint16
        ).reshape(32, 32)
    data[5] = 65535

    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=32,
        width=32,
        count=6,
        dtype="uint16",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(data)

    (data_dir / "multi_fake_alpha.tif.aux.xml").write_text(
        "<PAMDataset>"
        '<PAMRasterBand band="1"><ColorInterp>Gray</ColorInterp></PAMRasterBand>'
        '<PAMRasterBand band="2"><ColorInterp>Alpha</ColorInterp></PAMRasterBand>'
        "</PAMDataset>",
        encoding="utf-8",
    )

    client = TestClient(create_app(original_dir=data_dir))
    item = client.get("/api/rasters").json()["items"][0]
    rid = item["id"]
    details = client.get(f"/api/rasters/{rid}").json()

    assert details["kind"] == "multiband"
    assert details["bands"][1]["color_interp"] == "alpha"
    assert details["bands"][1]["stretch"] is not None
    assert any("alpha" in w for w in details["warnings"])

    z = details["max_zoom"]
    x, y = _lonlat_to_tile(30.05, 59.05, z)

    for band_idx in (1, 2):
        resp = client.get(
            f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png?style=gray&bands={band_idx}"
        )
        assert resp.status_code == 200
        arr = _decode_png(resp.content)
        assert (arr[3] == 255).any()
        assert not ((arr[3] > 0) & (arr[3] < 255)).any()