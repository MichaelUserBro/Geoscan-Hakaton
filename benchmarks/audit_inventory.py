from pathlib import Path

import rasterio
import csv
import json
import math
from rasterio.warp import transform_bounds

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "original"
INVENTORY_PATH = ROOT / "benchmarks" / "private" / "inventory.csv"
AUDIT_RESULTS_PATH = (
    ROOT / "benchmarks" / "private" / "audit_results.csv"
)

def find_rasters() -> list[Path]:
    return sorted(
        path for path in DATA_DIR.rglob("*")
        if path.is_file()
        and path.suffix.lower() in (".tif", ".tiff")
    )

def extract_metadata(src) -> dict:
    return {
        "width": src.width,
        "height": src.height,
        "count": src.count,
        "dtypes": list(src.dtypes),
        "colorinterp": [c.name for c in src.colorinterp],
        "descriptions": list(src.descriptions),
        "units": list(src.units),
        "scales": list(src.scales),
        "offsets": list(src.offsets),
        "nodatavals": list(src.nodatavals),
        "mask_flags": [
            [flag.name for flag in flags]
            for flags in src.mask_flag_enums
        ],
        "crs": str(src.crs) if src.crs else None,
        "affine": list(src.transform),
        "bounds": list(src.bounds),
        "is_tiled": src.is_tiled,
        "block_shapes": list(src.block_shapes),
        "compression": (
            src.compression.value if src.compression else None
        ),
        "overviews_b1": src.overviews(1),
        "bounds_wgs84": get_wgs84_bounds(src),
        "size_bytes": Path(src.name).stat().st_size,
        "layout": src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT"),
        "tags": src.tags(),
        "sidecars": [
            Path(file).relative_to(DATA_DIR).as_posix()
            for file in src.files
            if Path(file).resolve() != Path(src.name).resolve()
        ],
    }

def load_inventory() -> dict:
    with INVENTORY_PATH.open(
        "r", encoding="utf-8-sig", newline=""
    ) as file:
        return {
            row["rel_path"]: row
            for row in csv.DictReader(file)
        }

def normalize_value(key: str, value):
    if key in ("width", "height", "count", "size_bytes"):
        return int(value)

    if key == "is_tiled":
        if isinstance(value, str):
            return value.lower() == "true"
        return value

    if key in ("crs", "layout"):
        return value or None

    if key == "compression":
        return value.lower() if value else None

    if isinstance(value, str):
        value = json.loads(value)

    if key == "sidecars":

        return sorted(
            p.replace("\\", "/")
            for p in value
        )

    if key == "affine":
        if len(value) == 9 and value[6:] == [0, 0, 1]:
            return value[:6]
        return value

    if key == "nodatavals":
        return [
            str(float(v)) if v is not None else None
            for v in value
        ]

    return json.loads(json.dumps(value))

def compare_metadata(
    actual: dict, expected: dict
) -> list[str]:
    differences = []

    for key, value in actual.items():
        if key not in expected:
            differences.append(f"{key}: MISSING_FIELD")
            continue

        try:
            a = normalize_value(key, value)
            b = normalize_value(key, expected[key])

            if key == "sidecars":
                parent = Path(expected["rel_path"]).parent

                b = sorted(
                    (parent / p).as_posix()
                    if len(Path(p).parts) == 1
                    else p
                    for p in b
                )

            if key == "bounds_wgs84":
                if a is None or b is None:
                    if a != b:
                        differences.append(key)
                elif len(a) != 4 or len(b) != 4:
                    differences.append(key)
                elif not all(
                        math.isclose(x, y, rel_tol=0, abs_tol=1e-7)
                        for x, y in zip(a, b)
                ):
                    differences.append(key)

                continue

            if a != b:
                differences.append(key)


        except (ValueError, TypeError):
            differences.append(f"{key}: FORMAT_ERROR")

    return differences

def get_wgs84_bounds(src) -> list[float] | None:
    if src.crs is None:
        return None

    bounds = transform_bounds(
        src.crs,
        "EPSG:4326",
        *src.bounds,
        densify_pts=21,
    )

    if not all(math.isfinite(v) for v in bounds):
        return None

    return list(bounds)

MERCATOR_LIMIT = 85.0511287798066


def check_geography(bounds) -> str:
    if bounds is None:
        return "MISSING_OR_INVALID_CRS"

    if len(bounds) != 4:
        return "INVALID_BOUNDS"

    if not all(math.isfinite(v) for v in bounds):
        return "INVALID_BOUNDS"

    west, south, east, north = bounds

    if west > east:
        return "ANTIMERIDIAN"

    if west == east or south >= north:
        return "INVALID_BOUNDS"

    if west < -180 or east > 180:
        return "LONGITUDE_OUT_OF_RANGE"

    if south < -90 or north > 90:
        return "INVALID_BOUNDS"

    if south >= MERCATOR_LIMIT or north <= -MERCATOR_LIMIT:
        return "OUTSIDE_MERCATOR"

    if south < -MERCATOR_LIMIT or north > MERCATOR_LIMIT:
        return "PARTIAL_MERCATOR"

    return "OK"

def classify_raster(metadata: dict) -> str:
    colors = metadata["colorinterp"]
    count = metadata["count"]

    if all(c in colors for c in ("red", "green", "blue")):
        return "rgba" if "alpha" in colors else "rgb"

    if count == 1 and "palette" in colors:
        return "palette"

    if count == 1:
        return "scalar"

    if count == 2 and set(colors) == {"gray", "alpha"}:
        return "scalar"

    if count > 1:
        return "multiband"

    return "unknown"

def classify_complexity(metadata: dict, kind: str) -> str:
    is_uint8 = all(
        dtype == "uint8"
        for dtype in metadata["dtypes"]
    )

    if kind in ("rgb", "rgba"):
        return "L1" if is_uint8 else "L3"

    if kind in ("scalar", "palette"):
        return "L2" if is_uint8 else "L3"

    if kind == "multiband":
        return "L4"

    return "unknown"

def save_audit_results(rows: list[dict]) -> None:
    if not rows:
        return

    with AUDIT_RESULTS_PATH.open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=list(rows[0].keys())
        )

        writer.writeheader()
        writer.writerows(rows)

    print("Audit report saved")

def main() -> None:
    rasters = find_rasters()
    inventory = load_inventory()
    results = []

    print(f"Found rasters: {len(rasters)}")

    for i, path in enumerate(rasters, start=1):
        rel_path = path.relative_to(DATA_DIR).as_posix()
        expected = inventory.get(rel_path)

        if expected is None:
            print(f"Raster {i}: NOT_IN_INVENTORY")
            continue

        try:
            with rasterio.open(path, "r") as src:
                actual = extract_metadata(src)
                kind = classify_raster(actual)

                print(
                    f"  Size MiB: {actual['size_bytes'] / 1024 ** 2:.2f}"
                )
                print(f"  Tiled: {actual['is_tiled']}")
                print(f"  Blocks: {actual['block_shapes']}")
                print(f"  Overviews: {actual['overviews_b1']}")
                print(f"  Units: {actual['units']}")
                print(f"  Descriptions: {actual['descriptions']}")
                print(f"  Scales: {actual['scales']}")
                print(f"  Offsets: {actual['offsets']}")
                print(f"  Masks: {actual['mask_flags']}")
                print(f"  NoData: {actual['nodatavals']}")
                print(f"  Compression: {actual['compression']}")
                print(f"  Layout: {actual['layout']}")

                complexity = classify_complexity(actual, kind)

                print(
                    f"Raster {i}: "
                    f"kind={kind}, complexity={complexity}"
                )
                geography = check_geography(
                    actual["bounds_wgs84"]
                )

                print(f"Raster {i} geography: {geography}")
                differences = compare_metadata(
                    actual, expected
                )
                results.append({
                    "rel_path": rel_path,
                    "kind": kind,
                    "complexity": complexity,
                    "size_bytes": actual["size_bytes"],
                    "width": actual["width"],
                    "height": actual["height"],
                    "band_count": actual["count"],
                    "dtypes": json.dumps(actual["dtypes"]),
                    "colorinterp": json.dumps(actual["colorinterp"]),
                    "is_tiled": actual["is_tiled"],
                    "overviews": json.dumps(actual["overviews_b1"]),
                    "compression": actual["compression"],
                    "layout": actual["layout"],
                    "geography": geography,
                    "metadata_status": (
                        "match" if not differences else "mismatch"
                    ),
                    "differences": json.dumps(differences),
                    "semantic": "unknown",
                    "compatibility": "not_tested",
                    "notes": "",
                })

                if differences:
                    print(f"Raster {i}: {differences}")
                else:
                    print(f"Raster {i}: MATCH")


        except rasterio.errors.RasterioIOError:
            print(f"Raster {i}: READ_FAILED")
    save_audit_results(results)

if __name__ == "__main__":
    main()