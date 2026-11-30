import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from rasterio.warp import transform_bounds

from app.main import create_app
from conftest import create_no_crs_tif, create_projected_32636, create_rgb_4326

UNSUPPORTED_REQUIRED_KEYS = {
    "id",
    "name",
    "status",
    "kind",
    "size_bytes",
    "width",
    "height",
    "band_count",
    "crs",
    "bounds_wgs84",
    "bands",
    "is_tiled",
    "block_shapes",
    "overviews",
    "compression",
    "is_cog",
    "source",
    "revision",
    "min_zoom",
    "max_zoom",
    "default_style_id",
    "warnings",
    "error",
}


def test_t01_health_and_openapi_without_data(data_dir: Path) -> None:
    client = TestClient(create_app(original_dir=data_dir))

    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "api_version": 1}

    # OpenAPI доступен, Swagger/ReDoc отключены (без внешних CDN)
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404


def test_t02_catalog_empty_valid_corrupted_sidecars_and_refresh(data_dir: Path) -> None:
    client = TestClient(create_app(original_dir=data_dir))

    # Пустой каталог
    empty = client.get("/api/rasters")
    assert empty.status_code == 200
    assert empty.json() == {"items": []}

    # Валидный TIFF + sidecars + повреждённый TIFF
    valid_path = data_dir / "b_valid.tif"
    create_rgb_4326(valid_path)
    sidecar = data_dir / "b_valid.tif.aux.xml"
    sidecar.write_text("<PAMDataset></PAMDataset>", encoding="utf-8")
    (data_dir / "b_valid.tif.ovr").write_bytes(b"dummy")

    broken_path = data_dir / "a_broken.tif"
    broken_path.write_bytes(b"not-a-valid-geotiff")

    resp = client.get("/api/rasters")
    assert resp.status_code == 200
    items = resp.json()["items"]

    # Только TIFF, отсортированы по name, sidecars не попадают в items
    assert [i["name"] for i in items] == ["a_broken.tif", "b_valid.tif"]
    assert items[0]["status"] == "error"
    assert items[0]["error"]["code"] == "READ_FAILED"
    assert items[0]["default_style_id"] is None

    assert items[1]["status"] == "ready"
    rev_before = items[1]["revision"]

    # Изменение sidecar обновляет revision без перезапуска сервера
    time.sleep(0.02)
    sidecar.write_text("<PAMDataset><!-- updated --></PAMDataset>", encoding="utf-8")
    resp_after = client.get("/api/rasters")
    rev_after = resp_after.json()["items"][1]["revision"]
    assert rev_after != rev_before


def test_t03_rgb_epsg4326_bounds_and_band_order(data_dir: Path) -> None:
    create_rgb_4326(data_dir / "rgb_4326.tif")
    client = TestClient(create_app(original_dir=data_dir))

    list_item = client.get("/api/rasters").json()["items"][0]
    assert list_item["status"] == "ready"
    assert list_item["kind"] == "rgb"
    assert list_item["default_style_id"] == "rgb"
    assert list_item["bounds_wgs84"] == pytest.approx([30.0, 59.0, 30.1, 59.1], abs=1e-5)

    details_resp = client.get(f"/api/rasters/{list_item['id']}")
    assert details_resp.status_code == 200
    details = details_resp.json()

    assert details["revision"] == list_item["revision"]
    assert details["default_style_id"] == list_item["default_style_id"]
    assert details["crs"] == "EPSG:4326"
    assert details["band_count"] == 3
    assert [b["index"] for b in details["bands"]] == [1, 2, 3]
    assert [b["color_interp"] for b in details["bands"]] == ["red", "green", "blue"]
    assert details["min_zoom"] == 0
    assert 0 <= details["max_zoom"] <= 22


def test_t04_projected_crs_epsg32636_bounds(data_dir: Path) -> None:
    create_projected_32636(data_dir / "dem_32636.tif")
    client = TestClient(create_app(original_dir=data_dir))

    item = client.get("/api/rasters").json()["items"][0]
    details = client.get(f"/api/rasters/{item['id']}").json()

    expected = list(
        transform_bounds(
            "EPSG:32636", "EPSG:4326", 340000.0, 6540000.0, 345000.0, 6545000.0, densify_pts=21
        )
    )
    assert details["status"] == "ready"
    assert details["kind"] == "scalar"
    assert details["crs"] == "EPSG:32636"
    assert details["bounds_wgs84"] == pytest.approx(expected, abs=1e-4)
    assert details["bands"][0]["nodata"] == -9999.0


def test_t08_missing_crs_unsupported_and_corrupted_read_failed(data_dir: Path) -> None:
    create_no_crs_tif(data_dir / "no_crs.tif")
    (data_dir / "corrupt.tif").write_bytes(b"broken")
    client = TestClient(create_app(original_dir=data_dir))

    items = {i["name"]: i for i in client.get("/api/rasters").json()["items"]}

    # Отсутствующая CRS -> status unsupported, GET /details возвращает 200 с полной схемой
    no_crs_item = items["no_crs.tif"]
    assert no_crs_item["status"] == "unsupported"
    assert no_crs_item["default_style_id"] is None

    unsupported_resp = client.get(f"/api/rasters/{no_crs_item['id']}")
    assert unsupported_resp.status_code == 200
    payload = unsupported_resp.json()
    assert set(payload.keys()) == UNSUPPORTED_REQUIRED_KEYS
    assert payload["status"] == "unsupported"
    assert payload["min_zoom"] is None
    assert payload["max_zoom"] is None
    assert payload["default_style_id"] is None
    assert payload["error"]["code"] == "UNSUPPORTED_RASTER"

    # Повреждённый TIFF -> status error в списке, 422 READ_FAILED в details
    corrupt_item = items["corrupt.tif"]
    assert corrupt_item["status"] == "error"
    corrupt_resp = client.get(f"/api/rasters/{corrupt_item['id']}")
    assert corrupt_resp.status_code == 422
    assert corrupt_resp.json()["error"]["code"] == "READ_FAILED"


def test_t13_path_traversal_untrusted_id_and_no_path_leak(
    data_dir: Path, tmp_path: Path
) -> None:
    create_rgb_4326(data_dir / "inside.tif")
    client = TestClient(create_app(original_dir=data_dir))

    # Неизвестный ID и попытка path traversal
    for bad_id in ("unknown_id_123456789012", "..%2F..%2Fwindows%2Fsystem.ini"):
        resp = client.get(f"/api/rasters/{bad_id}")
        assert resp.status_code == 404
        body = resp.json()
        assert body["error"]["code"] == "RASTER_NOT_FOUND"
        assert str(tmp_path) not in resp.text

    # Проверка отсутствия абсолютных путей в успешном ответе
    list_resp = client.get("/api/rasters")
    assert str(tmp_path) not in list_resp.text
    assert str(data_dir) not in list_resp.text

    # Symlink за пределы data/original не должен попадать в каталог
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_tif = outside_dir / "secret.tif"
    create_rgb_4326(outside_tif)

    link_path = data_dir / "escape.tif"
    try:
        os.symlink(outside_tif, link_path)
    except OSError:
        pytest.skip("Создание symlink на Windows требует прав администратора или Developer Mode")

    names = [i["name"] for i in client.get("/api/rasters").json()["items"]]
    assert "escape.tif" not in names
    assert names == ["inside.tif"]