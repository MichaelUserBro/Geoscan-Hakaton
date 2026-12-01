import hashlib
import json
import math
from pathlib import Path

import numpy as np
import rasterio
from fastapi.testclient import TestClient
from rasterio.io import MemoryFile
from rasterio.shutil import copy as rio_copy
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
            return ds.read()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_striped_scalar_dem(path: Path) -> None:
    transform = from_bounds(30.0, 59.0, 30.1, 59.1, 64, 64)
    arr = np.linspace(100.0, 500.0, 64 * 64, dtype=np.float32).reshape(64, 64)
    arr[:16, :16] = -9999.0
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=64,
        width=64,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
        nodata=-9999.0,
        tiled=False,
    ) as dst:
        dst.write(arr, 1)


def _write_manifest(opt_dir: Path, payload: dict) -> None:
    (opt_dir / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def test_t12_verified_cog_preserves_metadata_masks_values_and_invalidates_cache(
    tmp_path: Path,
) -> None:
    orig_dir = tmp_path / "original"
    opt_dir = tmp_path / "optimized"
    orig_dir.mkdir()
    opt_dir.mkdir()

    orig_path = orig_dir / "dem_sample.tif"
    _create_striped_scalar_dem(orig_path)
    orig_hash_before = _sha256_file(orig_path)

    app = create_app(original_dir=orig_dir, optimized_dir=opt_dir, use_optimized=True)
    client = TestClient(app)

    # 1. До manifest работает baseline original
    item_orig = client.get("/api/rasters").json()["items"][0]
    rid = item_orig["id"]
    rev_orig = item_orig["revision"]
    det_orig = client.get(f"/api/rasters/{rid}").json()
    assert det_orig["source"] == "original"
    assert det_orig["is_cog"] is False

    z = det_orig["max_zoom"]
    x, y = _lonlat_to_tile(30.05, 59.05, z)

    t1 = client.get(
        f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
        params={"style": "gray", "rev": rev_orig},
    )
    assert t1.status_code == 200
    assert t1.headers.get("x-cache") == "MISS"
    t2 = client.get(
        f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
        params={"style": "gray", "rev": rev_orig},
    )
    assert t2.status_code == 200
    assert t2.headers.get("x-cache") == "HIT"
    assert app.state.tile_cache.current_bytes > 0
    arr_orig = _decode_png(t1.content)

    # 2. Создаём настоящий COG и регистрируем его как verified: true
    cog_path = opt_dir / "dem_sample.cog.tif"
    rio_copy(str(orig_path), str(cog_path), driver="COG", compress="LZW")
    _write_manifest(
        opt_dir,
        {
            "version": 1,
            "items": {
                rid: {
                    "path": "dem_sample.cog.tif",
                    "verified": True,
                }
            },
        },
    )

    # 3. Переключение на optimized: ID и имя сохранены, revision обновилась, кеш сброшен
    det_cog = client.get(f"/api/rasters/{rid}").json()
    rev_cog = det_cog["revision"]
    assert det_cog["id"] == rid
    assert det_cog["name"] == "dem_sample.tif"
    assert det_cog["source"] == "optimized"
    assert det_cog["is_cog"] is True
    assert rev_cog != rev_orig
    assert app.state.tile_cache.current_bytes == 0

    # Метаданные и NoData сохранены
    assert det_cog["crs"] == det_orig["crs"]
    assert det_cog["width"] == det_orig["width"]
    assert det_cog["height"] == det_orig["height"]
    assert det_cog["band_count"] == det_orig["band_count"]
    assert det_cog["bands"][0]["dtype"] == det_orig["bands"][0]["dtype"]
    assert det_cog["bands"][0]["nodata"] == det_orig["bands"][0]["nodata"]
    for a, b in zip(det_orig["bounds_wgs84"], det_cog["bounds_wgs84"]):
        assert abs(a - b) < 1e-6

    # 4. Старый rev -> 409 STALE_REVISION
    stale = client.get(
        f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
        params={"style": "gray", "rev": rev_orig},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_REVISION"

    # 5. Новый rev -> 200 MISS, маска прозрачности и значения тайла сохранены
    t_cog = client.get(
        f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
        params={"style": "gray", "rev": rev_cog},
    )
    assert t_cog.status_code == 200
    assert t_cog.headers.get("x-cache") == "MISS"
    arr_cog = _decode_png(t_cog.content)

    # Маска прозрачности идентична, видимые пиксели совпадают в пределах 1 уровня квантования
    assert np.array_equal(arr_orig[3] > 0, arr_cog[3] > 0)
    visible = arr_orig[3] > 0
    assert visible.any()
    max_diff = int(
        np.abs(arr_orig[0][visible].astype(int) - arr_cog[0][visible].astype(int)).max()
    )
    assert max_diff <= 1

    # Исходный файл не изменён
    assert _sha256_file(orig_path) == orig_hash_before


def test_t12_unverified_traversal_corrupt_mismatch_and_flag_off_fallback(
    tmp_path: Path,
) -> None:
    orig_dir = tmp_path / "original"
    opt_dir = tmp_path / "optimized"
    outside_dir = tmp_path / "outside"
    orig_dir.mkdir()
    opt_dir.mkdir()
    outside_dir.mkdir()

    orig_path = orig_dir / "dem.tif"
    _create_striped_scalar_dem(orig_path)

    valid_cog = opt_dir / "dem.cog.tif"
    rio_copy(str(orig_path), str(valid_cog), driver="COG", compress="LZW")

    outside_cog = outside_dir / "escape.cog.tif"
    rio_copy(str(orig_path), str(outside_cog), driver="COG", compress="LZW")

    app = create_app(original_dir=orig_dir, optimized_dir=opt_dir, use_optimized=True)
    client = TestClient(app)
    rid = client.get("/api/rasters").json()["items"][0]["id"]

    # A. verified: false -> остаётся original
    _write_manifest(opt_dir, {rid: {"path": "dem.cog.tif", "verified": False}})
    det_a = client.get(f"/api/rasters/{rid}").json()
    assert det_a["source"] == "original"

    # B. Path traversal -> откат на original, пути наружу не раскрываются
    _write_manifest(
        opt_dir, {rid: {"path": "../outside/escape.cog.tif", "verified": True}}
    )
    det_b = client.get(f"/api/rasters/{rid}").json()
    assert det_b["source"] == "original"
    assert det_b["status"] == "ready"
    assert "outside" not in json.dumps(det_b, ensure_ascii=False)

    # C. Битый COG -> откат на original + warning
    (opt_dir / "broken.cog.tif").write_bytes(b"not a valid tiff")
    _write_manifest(opt_dir, {rid: {"path": "broken.cog.tif", "verified": True}})
    det_c = client.get(f"/api/rasters/{rid}").json()
    assert det_c["source"] == "original"
    assert det_c["status"] == "ready"
    assert any("откат" in w.lower() for w in det_c["warnings"])

    # D. Структурно несовместимый COG (другие размеры) -> откат на original + warning
    wrong_src = tmp_path / "wrong_size.tif"
    with rasterio.open(
        wrong_src,
        "w",
        driver="GTiff",
        height=32,
        width=32,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=from_bounds(30.0, 59.0, 30.1, 59.1, 32, 32),
        nodata=-9999.0,
    ) as dst:
        dst.write(np.full((32, 32), 200.0, dtype=np.float32), 1)
    rio_copy(str(wrong_src), str(opt_dir / "mismatch.cog.tif"), driver="COG")
    _write_manifest(opt_dir, {rid: {"path": "mismatch.cog.tif", "verified": True}})
    det_d = client.get(f"/api/rasters/{rid}").json()
    assert det_d["source"] == "original"
    assert any("размеры" in w.lower() for w in det_d["warnings"])

    # E. Флаг use_optimized=False (для бенчмарков A/B) игнорирует валидный manifest
    _write_manifest(opt_dir, {rid: {"path": "dem.cog.tif", "verified": True}})
    app_direct = create_app(
        original_dir=orig_dir, optimized_dir=opt_dir, use_optimized=False
    )
    det_e = TestClient(app_direct).get(f"/api/rasters/{rid}").json()
    assert det_e["source"] == "original"