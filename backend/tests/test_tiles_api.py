import math
from pathlib import Path

import rasterio
from fastapi.testclient import TestClient
from rasterio.io import MemoryFile

from app.main import create_app
from conftest import create_no_crs_tif, create_projected_32636, create_rgb_4326


def _lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 1 << z
    x = int((lon + 180.0) / 360.0 * n)
    lat_rad = math.radians(lat)
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return x, y


def _decode_png(png_bytes: bytes) -> tuple[int, int, int, tuple[str, ...], object]:
    with MemoryFile(png_bytes) as mem:
        with mem.open() as ds:
            return ds.width, ds.height, ds.count, ds.dtypes, ds.read()


def test_t10_rgb_and_projected_tiles_are_valid_rgba_png(data_dir: Path) -> None:
    create_rgb_4326(data_dir / "rgb.tif")
    create_projected_32636(data_dir / "dem.tif")
    client = TestClient(create_app(original_dir=data_dir))

    items = {i["name"]: i for i in client.get("/api/rasters").json()["items"]}

    # 1. RGB EPSG:4326
    rgb_id = items["rgb.tif"]["id"]
    rgb_details = client.get(f"/api/rasters/{rgb_id}").json()
    w, s, e, n = rgb_details["bounds_wgs84"]
    z = rgb_details["max_zoom"]
    x, y = _lonlat_to_tile((w + e) / 2, (s + n) / 2, z)

    resp = client.get(
        f"/api/rasters/{rgb_id}/tiles/{z}/{x}/{y}.png",
        params={"style": "rgb", "rev": rgb_details["revision"]},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["cache-control"] == "no-store"

    width, height, count, dtypes, arr = _decode_png(resp.content)
    assert (width, height, count) == (256, 256, 4)
    assert dtypes == ("uint8", "uint8", "uint8", "uint8")
    opaque = arr[3] == 255
    assert opaque.any()
    assert int(arr[0][opaque][0]) == 200
    assert int(arr[1][opaque][0]) == 100
    assert int(arr[2][opaque][0]) == 50

    # 2. Projected EPSG:32636 (gray)
    dem_id = items["dem.tif"]["id"]
    dem_details = client.get(f"/api/rasters/{dem_id}").json()
    dw, ds_, de, dn = dem_details["bounds_wgs84"]
    dz = dem_details["max_zoom"]
    dx, dy = _lonlat_to_tile((dw + de) / 2, (ds_ + dn) / 2, dz)

    dem_resp = client.get(
        f"/api/rasters/{dem_id}/tiles/{dz}/{dx}/{dy}.png",
        params={"rev": dem_details["revision"]},
    )
    assert dem_resp.status_code == 200
    w2, h2, c2, d2, arr2 = _decode_png(dem_resp.content)
    assert (w2, h2, c2) == (256, 256, 4)
    assert d2 == ("uint8", "uint8", "uint8", "uint8")
    assert (arr2[3] > 0).any()


def test_t09_out_of_bounds_and_error_contracts(data_dir: Path) -> None:
    create_rgb_4326(data_dir / "rgb.tif")
    create_no_crs_tif(data_dir / "no_crs.tif")
    client = TestClient(create_app(original_dir=data_dir))

    items = {i["name"]: i for i in client.get("/api/rasters").json()["items"]}
    rgb_id = items["rgb.tif"]["id"]
    rgb_details = client.get(f"/api/rasters/{rgb_id}").json()
    no_crs_id = items["no_crs.tif"]["id"]

    # Тайл вне покрытия -> 200 прозрачный 256x256 RGBA PNG
    z = max(4, min(rgb_details["max_zoom"], 10))
    oob = client.get(f"/api/rasters/{rgb_id}/tiles/{z}/0/0.png")
    assert oob.status_code == 200
    assert oob.headers["content-type"] == "image/png"
    w, h, c, _, arr = _decode_png(oob.content)
    assert (w, h, c) == (256, 256, 4)
    assert int(arr[3].max()) == 0

    # Неизвестный ID -> 404
    not_found = client.get("/api/rasters/000000000000000000000000/tiles/0/0/0.png")
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "RASTER_NOT_FOUND"

    # Неподдерживаемый растр -> 422 UNSUPPORTED_RASTER
    unsup = client.get(f"/api/rasters/{no_crs_id}/tiles/0/0/0.png")
    assert unsup.status_code == 422
    assert unsup.json()["error"]["code"] == "UNSUPPORTED_RASTER"

    # Устаревшая ревизия -> 409 STALE_REVISION
    stale = client.get(
        f"/api/rasters/{rgb_id}/tiles/0/0/0.png",
        params={"rev": "outdated-rev"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_REVISION"

    # Невалидные z/x/y -> 422 INVALID_TILE
    bad_z = client.get(f"/api/rasters/{rgb_id}/tiles/23/0/0.png")
    assert bad_z.status_code == 422
    assert bad_z.json()["error"]["code"] == "INVALID_TILE"

    bad_xy = client.get(f"/api/rasters/{rgb_id}/tiles/1/5/0.png")
    assert bad_xy.status_code == 422
    assert bad_xy.json()["error"]["code"] == "INVALID_TILE"

    # Невалидный стиль / bands -> 422 INVALID_STYLE
    bad_style = client.get(
        f"/api/rasters/{rgb_id}/tiles/0/0/0.png",
        params={"style": "unknown_preset"},
    )
    assert bad_style.status_code == 422
    assert bad_style.json()["error"]["code"] == "INVALID_STYLE"

    bad_bands = client.get(
        f"/api/rasters/{rgb_id}/tiles/0/0/0.png",
        params={"style": "rgb", "bands": "1,2,99"},
    )
    assert bad_bands.status_code == 422
    assert bad_bands.json()["error"]["code"] == "INVALID_STYLE"


def test_t09_semaphore_returns_503_when_busy(data_dir: Path) -> None:
    create_rgb_4326(data_dir / "rgb.tif")
    app = create_app(
        original_dir=data_dir,
        max_concurrent_renders=1,
        render_acquire_timeout_s=0.05,
    )
    client = TestClient(app)
    rgb_id = client.get("/api/rasters").json()["items"][0]["id"]

    # Занимаем единственный слот семафора
    assert app.state.tile_service._semaphore.acquire(blocking=False)
    try:
        busy = client.get(f"/api/rasters/{rgb_id}/tiles/0/0/0.png")
        assert busy.status_code == 503
        assert busy.json()["error"]["code"] == "BUSY"
    finally:
        app.state.tile_service._semaphore.release()