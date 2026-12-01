import os
from pathlib import Path

# Корень репозитория: .../Geoscan-Hakaton
PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]

def _resolve_dir(env_var: str, default_relative: str) -> Path:
    raw = os.getenv(env_var)
    if raw:
        return Path(raw).expanduser().resolve()
    return (PROJECT_ROOT / default_relative).resolve()

DATA_DIR: Path = _resolve_dir("GEORASTER_DATA_DIR", "data")
ORIGINAL_DATA_DIR: Path = _resolve_dir("GEORASTER_ORIGINAL_DIR", "data/original")
OPTIMIZED_DATA_DIR: Path = _resolve_dir("GEORASTER_OPTIMIZED_DIR", "data/optimized")

MAX_CONCURRENT_RENDERS: int = int(os.getenv("GEORASTER_MAX_CONCURRENT_RENDERS", "4"))
RENDER_ACQUIRE_TIMEOUT_S: float = float(os.getenv("GEORASTER_RENDER_TIMEOUT_S", "10.0"))
GDAL_CACHE_MAX_MB: int = int(os.getenv("GEORASTER_GDAL_CACHE_MB", "128"))

TILE_CACHE_ENABLED: bool = os.getenv("GEORASTER_TILE_CACHE_ENABLED", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
TILE_CACHE_MAX_BYTES: int = int(
    os.getenv("GEORASTER_TILE_CACHE_BYTES", str(128 * 1024 * 1024))
)
METRICS_MAX_SAMPLE_WINDOW: int = 1000
METRICS_SAMPLE_WINDOW: int = max(
    1,
    min(
        METRICS_MAX_SAMPLE_WINDOW,
        int(os.getenv("GEORASTER_METRICS_WINDOW", str(METRICS_MAX_SAMPLE_WINDOW))),
    ),
)
RENDER_CONFIG_VERSION: str = "v1"

USE_OPTIMIZED_DATA: bool = os.getenv("GEORASTER_USE_OPTIMIZED", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
OPTIMIZED_MANIFEST_FILENAME: str = "manifest.json"