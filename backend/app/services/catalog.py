import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.config import ORIGINAL_DATA_DIR, RENDER_CONFIG_VERSION
from app.gis.metadata import RasterReadError, read_raster_bundle
from app.models.rasters import (
    ErrorDetail,
    RasterDetails,
    RasterStylesResponse,
    RasterSummary,
)

TIFF_SUFFIXES = {".tif", ".tiff"}
SIDECAR_SUFFIXES = (".aux.xml", ".ovr", ".msk", ".tfw", ".tifw", ".wld")


class RasterNotFoundError(Exception):
    """Запрошенный ID отсутствует в каталоге."""


class UnsupportedRasterError(Exception):
    """Растр имеет статус unsupported."""


@dataclass(frozen=True)
class CatalogEntry:
    raster_id: str
    rel_path: str
    path: Path
    revision: Optional[str]
    details: Optional[RasterDetails]
    styles: Optional[RasterStylesResponse]
    summary: RasterSummary
    alpha_band_index: Optional[int] = None
    read_error: Optional[str] = None


def _compute_raster_id(rel_path: str) -> str:
    return hashlib.sha256(rel_path.encode("utf-8")).hexdigest()[:24]


def _find_sidecars(tif_path: Path, root: Path) -> list[Path]:
    found: dict[str, Path] = {}
    for ext in SIDECAR_SUFFIXES:
        for candidate in (
            tif_path.with_name(tif_path.name + ext),
            tif_path.with_suffix(ext),
        ):
            try:
                if not candidate.is_file():
                    continue
                resolved = candidate.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    continue
                found[candidate.name] = resolved
            except OSError:
                continue
    return [found[name] for name in sorted(found)]


def _compute_revision(
    tif_path: Path,
    sidecars: list[Path],
    source: str = "original",
    render_version: str = RENDER_CONFIG_VERSION,
) -> Optional[str]:
    hasher = hashlib.sha256()
    hasher.update(f"rules:{render_version};source:{source};".encode("utf-8"))
    try:
        st = tif_path.stat()
        hasher.update(f"src:{st.st_size}:{st.st_mtime_ns};".encode("utf-8"))
        for sc in sidecars:
            sc_st = sc.stat()
            hasher.update(
                f"sc:{sc.name}:{sc_st.st_size}:{sc_st.st_mtime_ns};".encode("utf-8")
            )
    except OSError:
        return None
    return hasher.hexdigest()[:16]


def _summary_from_details(details: RasterDetails) -> RasterSummary:
    return RasterSummary(
        id=details.id,
        name=details.name,
        status=details.status,
        kind=details.kind,
        size_bytes=details.size_bytes,
        bounds_wgs84=details.bounds_wgs84,
        revision=details.revision,
        default_style_id=details.default_style_id,
        error=details.error,
    )


class RasterCatalog:
    def __init__(self, original_dir: Optional[Path] = None) -> None:
        self._original_dir = (original_dir or ORIGINAL_DATA_DIR).resolve()
        self._lock = threading.Lock()
        self._cache: dict[str, CatalogEntry] = {}

    @property
    def original_dir(self) -> Path:
        return self._original_dir

    def _scan_files(self) -> list[tuple[str, str, Path]]:
        root = self._original_dir
        if not root.exists() or not root.is_dir():
            return []

        discovered: list[tuple[str, str, Path]] = []
        seen_ids: dict[str, str] = {}

        for path in sorted(root.rglob("*")):
            if path.suffix.lower() not in TIFF_SUFFIXES:
                continue
            try:
                if not path.is_file():
                    continue
                resolved = path.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    continue
                rel_path = path.relative_to(root).as_posix()
            except (OSError, ValueError):
                continue

            raster_id = _compute_raster_id(rel_path)
            if raster_id in seen_ids and seen_ids[raster_id] != rel_path:
                raise RuntimeError(
                    f"Обнаружена коллизия ID растра {raster_id} для {rel_path}."
                )
            seen_ids[raster_id] = rel_path
            discovered.append((raster_id, rel_path, resolved))

        return discovered

    def _build_entry(self, raster_id: str, rel_path: str, path: Path) -> CatalogEntry:
        sidecars = _find_sidecars(path, self._original_dir)
        revision = _compute_revision(path, sidecars)

        with self._lock:
            cached = self._cache.get(raster_id)
            if (
                cached is not None
                and revision is not None
                and cached.revision == revision
                and cached.rel_path == rel_path
            ):
                return cached

        size_bytes: Optional[int] = None
        try:
            size_bytes = path.stat().st_size
        except OSError:
            size_bytes = None

        if revision is None:
            err_msg = "Не удалось прочитать файл растра."
            summary = RasterSummary(
                id=raster_id,
                name=path.name,
                status="error",
                kind=None,
                size_bytes=size_bytes,
                bounds_wgs84=None,
                revision=None,
                default_style_id=None,
                error=ErrorDetail(code="READ_FAILED", message=err_msg),
            )
            return CatalogEntry(
                raster_id=raster_id,
                rel_path=rel_path,
                path=path,
                revision=None,
                details=None,
                styles=None,
                summary=summary,
                read_error=err_msg,
            )

        try:
            details, styles, alpha_band_index = read_raster_bundle(
                path=path,
                raster_id=raster_id,
                revision=revision,
                source="original",
            )
            return CatalogEntry(
                raster_id=raster_id,
                rel_path=rel_path,
                path=path,
                revision=revision,
                details=details,
                styles=styles,
                summary=_summary_from_details(details),
                alpha_band_index=alpha_band_index,
            )
        except RasterReadError as exc:
            err_msg = str(exc) or "Не удалось прочитать метаданные GeoTIFF."
            summary = RasterSummary(
                id=raster_id,
                name=path.name,
                status="error",
                kind=None,
                size_bytes=size_bytes,
                bounds_wgs84=None,
                revision=revision,
                default_style_id=None,
                error=ErrorDetail(code="READ_FAILED", message=err_msg),
            )
            return CatalogEntry(
                raster_id=raster_id,
                rel_path=rel_path,
                path=path,
                revision=revision,
                details=None,
                styles=None,
                summary=summary,
                read_error=err_msg,
            )

    def _refresh_snapshot(self) -> dict[str, CatalogEntry]:
        files = self._scan_files()
        snapshot: dict[str, CatalogEntry] = {}
        for raster_id, rel_path, path in files:
            snapshot[raster_id] = self._build_entry(raster_id, rel_path, path)

        with self._lock:
            self._cache = snapshot
        return snapshot

    def list_rasters(self) -> list[RasterSummary]:
        snapshot = self._refresh_snapshot()
        items = [entry.summary for entry in snapshot.values()]
        items.sort(key=lambda item: (item.name, item.id))
        return items

    def resolve(self, raster_id: str) -> CatalogEntry:
        snapshot = self._refresh_snapshot()
        entry = snapshot.get(raster_id)
        if entry is None:
            raise RasterNotFoundError("Растр с указанным ID не найден.")
        return entry

    def get_details(self, raster_id: str) -> RasterDetails:
        entry = self.resolve(raster_id)
        if entry.details is None:
            raise RasterReadError(entry.read_error or "Метаданные растра нечитаемы.")
        return entry.details

    def get_styles(self, raster_id: str) -> RasterStylesResponse:
        entry = self.resolve(raster_id)
        if entry.details is None:
            raise RasterReadError(entry.read_error or "Метаданные растра нечитаемы.")
        if entry.details.status != "ready" or entry.styles is None:
            raise UnsupportedRasterError(
                entry.details.error.message
                if entry.details.error
                else "Растр не поддерживается."
            )
        return entry.styles