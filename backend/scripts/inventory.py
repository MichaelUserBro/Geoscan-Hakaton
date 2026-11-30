import csv
import json
from pathlib import Path
from typing import Any

import rasterio
from rasterio.warp import transform_bounds

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ORIGINAL_DIR = (PROJECT_ROOT / "data" / "original").resolve()
OUTPUT_CSV = (PROJECT_ROOT / "benchmarks" / "private" / "inventory.csv").resolve()

TIFF_SUFFIXES = {".tif", ".tiff"}
SIDECAR_SUFFIXES = (".aux.xml", ".ovr", ".msk", ".tfw", ".tifw", ".wld")

FIELDNAMES = [
    "rel_path",
    "size_bytes",
    "width",
    "height",
    "count",
    "dtypes",
    "colorinterp",
    "descriptions",
    "units",
    "scales",
    "offsets",
    "nodatavals",
    "mask_flags",
    "is_tiled",
    "block_shapes",
    "compression",
    "overviews_b1",
    "crs",
    "affine",
    "bounds",
    "bounds_wgs84",
    "layout",
    "tags",
    "sidecars",
    "error",
]


def find_sidecars(tif_path: Path) -> list[str]:
    found: list[str] = []
    for ext in SIDECAR_SUFFIXES:
        candidates = [
            tif_path.with_name(tif_path.name + ext),
            tif_path.with_suffix(ext),
        ]
        for candidate in candidates:
            if candidate.exists() and candidate.name not in found:
                found.append(candidate.name)
    return sorted(found)


def safe_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def inspect_raster(tif_path: Path) -> dict[str, Any]:
    rel_path = tif_path.relative_to(ORIGINAL_DIR).as_posix()
    row: dict[str, Any] = {key: "" for key in FIELDNAMES}
    row["rel_path"] = rel_path
    row["size_bytes"] = tif_path.stat().st_size
    row["sidecars"] = safe_json(find_sidecars(tif_path))

    try:
        with rasterio.open(tif_path, "r") as src:
            row["width"] = src.width
            row["height"] = src.height
            row["count"] = src.count
            row["dtypes"] = safe_json(list(src.dtypes))
            row["colorinterp"] = safe_json([ci.name for ci in src.colorinterp])
            row["descriptions"] = safe_json(list(src.descriptions))
            row["units"] = safe_json(list(src.units))
            row["scales"] = safe_json(list(src.scales))
            row["offsets"] = safe_json(list(src.offsets))
            row["nodatavals"] = safe_json(
                [None if v is None else str(v) for v in src.nodatavals]
            )
            row["mask_flags"] = safe_json(
                [[f.name for f in flags] for flags in src.mask_flag_enums]
            )
            row["is_tiled"] = src.is_tiled
            row["block_shapes"] = safe_json([list(b) for b in src.block_shapes])
            row["compression"] = src.compression.name if src.compression else ""
            row["overviews_b1"] = safe_json(src.overviews(1) if src.count >= 1 else [])
            row["crs"] = src.crs.to_string() if src.crs else ""
            row["affine"] = safe_json(list(src.transform)[:6])
            row["bounds"] = safe_json(
                [src.bounds.left, src.bounds.bottom, src.bounds.right, src.bounds.top]
            )

            if src.crs:
                try:
                    wgs84 = transform_bounds(
                        src.crs, "EPSG:4326", *src.bounds, densify_pts=21
                    )
                    row["bounds_wgs84"] = safe_json(list(wgs84))
                except Exception as exc:
                    row["error"] = f"bounds_wgs84 error: {type(exc).__name__}"

            img_struct = src.tags(ns="IMAGE_STRUCTURE")
            row["layout"] = img_struct.get("LAYOUT", "")

            # Ограниченный набор тегов без раздувания CSV
            raw_tags = dict(list(src.tags().items())[:20])
            row["tags"] = safe_json(raw_tags)
    except Exception as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"

    return row


def main() -> None:
    if not ORIGINAL_DIR.exists():
        raise SystemExit(f"Directory not found: {ORIGINAL_DIR}")

    tif_files: list[Path] = []
    for path in sorted(ORIGINAL_DIR.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in TIFF_SUFFIXES:
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(ORIGINAL_DIR):
            continue
        tif_files.append(path)

    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    rows = [inspect_raster(p) for p in tif_files]

    with OUTPUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Scanned {len(rows)} TIFF files -> {OUTPUT_CSV.relative_to(PROJECT_ROOT).as_posix()}")
    for r in rows:
        status = f"ERROR ({r['error']})" if r["error"] else "OK"
        print(
            f"  {r['rel_path']} | {r['width']}x{r['height']} | bands={r['count']} | "
            f"dtypes={r['dtypes']} | crs={r['crs'] or 'NONE'} | {status}"
        )


if __name__ == "__main__":
    main()