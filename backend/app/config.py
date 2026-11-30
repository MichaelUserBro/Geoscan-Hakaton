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