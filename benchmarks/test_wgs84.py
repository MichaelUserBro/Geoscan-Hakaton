import math

from rasterio.io import MemoryFile
from rasterio.transform import from_bounds


from audit_inventory import get_wgs84_bounds, check_geography


def check_bounds(crs, source_bounds, expected):
    with MemoryFile() as mem:
        with mem.open(
            driver="GTiff",
            width=10,
            height=10,
            count=1,
            dtype="uint8",
            crs=crs,
            transform=from_bounds(
                *source_bounds, 10, 10
            ),
        ) as src:
            actual = get_wgs84_bounds(src)

            assert actual is not None

            assert all(
                math.isclose(a, b, rel_tol=0, abs_tol=1e-7)
                for a, b in zip(actual, expected)
            ), f"{crs}: bounds mismatch"

            print(f"{crs}: PASS")


def test_geography():
    cases = [
        ("Normal", [30, 59, 31, 60], "OK"),
        ("Missing CRS", None, "MISSING_OR_INVALID_CRS"),
        ("Invalid bounds", [30, 60, 31, 59], "INVALID_BOUNDS"),
        ("Partial north", [30, 80, 31, 89], "PARTIAL_MERCATOR"),
        ("Partial south", [30, -89, 31, -80], "PARTIAL_MERCATOR"),
        ("Outside north", [30, 86, 31, 89], "OUTSIDE_MERCATOR"),
        ("Outside south", [30, -89, 31, -86], "OUTSIDE_MERCATOR"),
        ("Antimeridian", [170, 10, -170, 20], "ANTIMERIDIAN"),
        ("Invalid longitude", [170, 10, 190, 20], "LONGITUDE_OUT_OF_RANGE"),
        ("NaN bounds", [30, 59, float("nan"), 60], "INVALID_BOUNDS"),
    ]

    for name, bounds, expected in cases:
        actual = check_geography(bounds)

        assert actual == expected, (
            f"{name}: expected {expected}, got {actual}"
        )

        print(f"{name}: PASS")


def main():
    check_bounds(
        "EPSG:4326",
        (30, 59, 31, 60),
        (30, 59, 31, 60),
    )

    check_bounds(
        "EPSG:3857",
        (0, 0, 111319.49079327357, 111325.1428663851),
        (0, 0, 1, 1),
    )
    test_geography()

if __name__ == "__main__":
    main()