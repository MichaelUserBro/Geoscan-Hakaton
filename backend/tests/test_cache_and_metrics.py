import concurrent.futures
import math
import re
import time
from pathlib import Path

from fastapi.testclient import TestClient
from rasterio.io import MemoryFile

from app.main import create_app
from conftest import create_rgb_4326

METRICS_KEYS = {
    "uptime_s",
    "tile_requests",
    "tile_success",
    "tile_errors",
    "cache_hits",
    "cache_misses",
    "cache_bypass",
    "cache_bytes",
    "latency_p50_ms",
    "latency_p95_ms",
    "sample_count",
}


def _lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 1 << z
    x = int((lon + 180.0) / 360.0 * n)
    lat_rad = math.radians(lat)
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return x, y


def test_t11_metrics_empty_and_cache_hit_miss_style_revision_isolation(
    data_dir: Path,
) -> None:
    tif_path = data_dir / "rgb.tif"
    create_rgb_4326(tif_path)
    client = TestClient(create_app(original_dir=data_dir))

    # 1. Пустое окно метрик до первого тайла: latency == null, счётчики == 0
    m0 = client.get("/api/metrics")
    assert m0.status_code == 200
    body0 = m0.json()
    assert set(body0.keys()) == METRICS_KEYS
    assert body0["tile_requests"] == 0
    assert body0["sample_count"] == 0
    assert body0["latency_p50_ms"] is None
    assert body0["latency_p95_ms"] is None

    item = client.get("/api/rasters").json()["items"][0]
    rid = item["id"]
    rev1 = item["revision"]
    z = client.get(f"/api/rasters/{rid}").json()["max_zoom"]
    x, y = _lonlat_to_tile(30.05, 59.05, z)

    # 2. Первый запрос -> MISS + Server-Timing + no-store
    r1 = client.get(
        f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
        params={"style": "rgb", "rev": rev1},
    )
    assert r1.status_code == 200
    assert r1.headers.get("x-cache") == "MISS"
    assert r1.headers.get("cache-control") == "no-store"
    assert re.search(r"tile;dur=\d+(?:\.\d+)?", r1.headers.get("server-timing", ""))

    # 3. Повторный идентичный запрос -> HIT и байты совпадают
    r2 = client.get(
        f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
        params={"style": "rgb", "rev": rev1},
    )
    assert r2.status_code == 200
    assert r2.headers.get("x-cache") == "HIT"
    assert r2.content == r1.content

    # 4. Смена стиля -> MISS (не отдаёт старый PNG)
    r_gray = client.get(
        f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
        params={"style": "gray", "rev": rev1},
    )
    assert r_gray.status_code == 200
    assert r_gray.headers.get("x-cache") == "MISS"
    assert r_gray.content != r1.content

    # 5. Ошибка (422) не кешируется и увеличивает tile_errors
    bytes_before_err = client.get("/api/metrics").json()["cache_bytes"]
    r_err = client.get(
        f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
        params={"style": "nonexistent", "rev": rev1},
    )
    assert r_err.status_code == 422

    m1 = client.get("/api/metrics").json()
    assert m1["tile_requests"] == 4
    assert m1["tile_success"] == 3
    assert m1["tile_errors"] == 1
    assert m1["cache_hits"] == 1
    assert m1["cache_misses"] == 2
    assert m1["cache_bytes"] == bytes_before_err > 0
    assert m1["sample_count"] == 3
    assert isinstance(m1["latency_p50_ms"], (int, float))
    assert isinstance(m1["latency_p95_ms"], (int, float))

    # 6. Изоляция по revision: изменение sidecar меняет rev -> старый rev даёт 409, новый -> MISS
    time.sleep(0.02)
    (data_dir / "rgb.tif.aux.xml").write_text("<PAMDataset/>", encoding="utf-8")
    rev2 = client.get("/api/rasters").json()["items"][0]["revision"]
    assert rev2 != rev1

    assert (
        client.get(
            f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
            params={"style": "rgb", "rev": rev1},
        ).status_code
        == 409
    )
    r_rev2 = client.get(
        f"/api/rasters/{rid}/tiles/{z}/{x}/{y}.png",
        params={"style": "rgb", "rev": rev2},
    )
    assert r_rev2.status_code == 200
    assert r_rev2.headers.get("x-cache") == "MISS"


def test_t14_parallel_tile_requests_no_hangs_or_handle_leaks(data_dir: Path) -> None:
    tif_path = data_dir / "parallel_rgb.tif"
    create_rgb_4326(tif_path)
    app = create_app(original_dir=data_dir)
    client = TestClient(app)

    item = client.get("/api/rasters").json()["items"][0]
    rid = item["id"]
    rev = item["revision"]
    z = client.get(f"/api/rasters/{rid}").json()["max_zoom"]
    cx, cy = _lonlat_to_tile(30.05, 59.05, z)

    # 8 параллельных запросов (разные и повторяющиеся тайлы)
    coords = [
        (z, cx, cy, "rgb"),
        (z, cx, cy, "gray"),
        (z, max(0, cx - 1), cy, "rgb"),
        (z, cx, max(0, cy - 1), "rgb"),
        (z, cx, cy, "rgb"),
        (z, 0, 0, "rgb"),
        (z, cx, cy, "gray"),
        (0, 0, 0, "rgb"),
    ]

    def fetch(args: tuple[int, int, int, str]) -> tuple[int, bytes, str]:
        tz, tx, ty, st = args
        resp = client.get(
            f"/api/rasters/{rid}/tiles/{tz}/{tx}/{ty}.png",
            params={"style": st, "rev": rev},
        )
        return resp.status_code, resp.content, resp.headers.get("content-type", "")

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch, coords))

    for status, content, ctype in results:
        assert status in (200, 503)
        if status == 200:
            assert ctype == "image/png"
            with MemoryFile(content) as mem:
                with mem.open() as ds:
                    assert (ds.width, ds.height, ds.count) == (256, 256, 4)

    # На Windows удаление исходного TIFF после запросов проверяет, что ни один дескриптор не утёк
    tif_path.unlink()
    assert not tif_path.exists()

def test_t11_metrics_window_clamped_to_contract_max_1000(data_dir: Path) -> None:
    app = create_app(original_dir=data_dir, metrics_sample_window=1001)
    store = app.state.metrics
    for i in range(1005):
        store.record_success("HIT", float(i + 1))

    client = TestClient(app)
    resp = client.get("/api/metrics")
    assert resp.status_code == 200
    body = resp.json()
    assert body["tile_requests"] == 1005
    assert body["tile_success"] == 1005
    assert body["sample_count"] == 1000