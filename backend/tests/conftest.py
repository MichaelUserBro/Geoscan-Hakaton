import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.enums import ColorInterp
from rasterio.transform import Affine, from_bounds

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def create_rgb_4326(path: Path) -> None:
    width, height = 32, 32
    transform = from_bounds(30.0, 59.0, 30.1, 59.1, width, height)
    data = np.zeros((3, height, width), dtype=np.uint8)
    data[0] = 200
    data[1] = 100
    data[2] = 50

    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=3,
        dtype="uint8",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(data)
        dst.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue)


def create_projected_32636(path: Path) -> None:
    width, height = 32, 32
    transform = from_bounds(340000.0, 6540000.0, 345000.0, 6545000.0, width, height)
    data = np.linspace(10.0, 80.0, width * height, dtype=np.float32).reshape(
        (1, height, width)
    )

    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=1,
        dtype="float32",
        crs="EPSG:32636",
        transform=transform,
        nodata=-9999.0,
    ) as dst:
        dst.write(data)
        dst.colorinterp = (ColorInterp.gray,)


def create_no_crs_tif(path: Path) -> None:
    data = np.full((1, 16, 16), 42, dtype=np.uint8)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=16,
        width=16,
        count=1,
        dtype="uint8",
        crs=None,
        transform=Affine.identity(),
    ) as dst:
        dst.write(data)


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    root = tmp_path / "original"
    root.mkdir(parents=True, exist_ok=True)
    return root