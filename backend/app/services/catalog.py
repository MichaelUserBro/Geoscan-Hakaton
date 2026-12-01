import hashlib
import json
import math
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import rasterio
from rasterio.crs import CRS
from rasterio.warp import transform_bounds

from app.config import (
    OPTIMIZED_DATA_DIR,
    OPTIMIZED_MANIFEST_FILENAME,
    ORIGINAL_DATA_DIR,
    RENDER_CONFIG_VERSION,
    USE_OPTIMIZED_DATA,
)
from app.gis.metadata import RasterReadError, read_raster_bundle
from app.models.rasters import (
    ErrorDetail,
    RasterDetails,
    RasterStylesResponse,
    RasterSummary,
)

TIFF_SUFFIXES = {".tif", ".tiff"}
SIDECAR_SUFFIXES = (".aux.xml", ".ovr", ".msk", ".tfw", ".tifw", ".wld")
BOUNDS_TOLERANCE_DEG = 1e-4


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
    state_fingerprint: Optional[str] = None


@dataclass(frozen=True)
class _ManifestDecision:
    path: Optional[Path] = None
    warning: Optional[str] = None
    token: str = "orig"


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
    extra_files: Optional[list[Path]] = None,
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
        if extra_files:
            for extra in extra_files:
                ex_st = extra.stat()
                hasher.update(
                    f"ex:{extra.name}:{ex_st.st_size}:{ex_st.st_mtime_ns};".encode(
                        "utf-8"
                    )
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


def _append_warning(details: RasterDetails, message: str) -> RasterDetails:
    if message in details.warnings:
        return details
    return details.model_copy(update={"warnings": [*details.warnings, message]})


def _verify_optimized_matches_original(
    orig_path: Path,
    opt_details: RasterDetails,
) -> Optional[str]:
    """Сверяет структурную эквивалентность COG с исходником без чтения пикселей."""
    if opt_details.status != "ready":
        return "Оптимизированный файл не имеет статуса ready."

    try:
        with rasterio.open(orig_path, "r") as orig:
            if orig.width != opt_details.width or orig.height != opt_details.height:
                return "Размеры оптимизированного файла не совпадают с исходником."
            if orig.count != opt_details.band_count:
                return "Число каналов оптимизированного файла не совпадает с исходником."

            opt_bands = opt_details.bands or []
            if len(opt_bands) != orig.count:
                return "Список каналов оптимизированного файла не совпадает с исходником."

            for idx in range(orig.count):
                if orig.dtypes[idx] != opt_bands[idx].dtype:
                    return "Типы данных каналов оптимизированного файла не совпадают с исходником."
                raw_nd = orig.nodatavals[idx]
                orig_nd = (
                    float(raw_nd)
                    if raw_nd is not None and math.isfinite(float(raw_nd))
                    else None
                )
                opt_nd = opt_bands[idx].nodata
                if (orig_nd is None) != (opt_nd is None):
                    return "Значения NoData оптимизированного файла не совпадают с исходником."
                if orig_nd is not None and opt_nd is not None:
                    if not math.isclose(orig_nd, opt_nd, rel_tol=1e-6, abs_tol=1e-6):
                        return "Значения NoData оптимизированного файла не совпадают с исходником."

            if orig.crs is None or not opt_details.crs:
                return "Не удалось подтвердить совпадение CRS оптимизированного файла."
            if CRS.from_user_input(opt_details.crs) != orig.crs:
                return "CRS оптимизированного файла не совпадает с исходником."

            if not opt_details.bounds_wgs84 or len(opt_details.bounds_wgs84) != 4:
                return "Отсутствуют WGS84 границы оптимизированного файла."
            orig_bounds = transform_bounds(
                orig.crs, "EPSG:4326", *orig.bounds, densify_pts=21
            )
            clamped_orig = (
                max(orig_bounds[0], -180.0),
                max(orig_bounds[1], -85.05112878),
                min(orig_bounds[2], 180.0),
                min(orig_bounds[3], 85.05112878),
            )
            for a, b in zip(clamped_orig, opt_details.bounds_wgs84):
                if not math.isfinite(a) or abs(a - b) > BOUNDS_TOLERANCE_DEG:
                    return "Границы оптимизированного файла не совпадают с исходником."
    except Exception:
        return "Не удалось сверить оптимизированный файл с исходником."

    return None


class RasterCatalog:
    def __init__(
        self,
        original_dir: Optional[Path] = None,
        optimized_dir: Optional[Path] = None,
        use_optimized: bool = USE_OPTIMIZED_DATA,
        on_raster_invalidated: Optional[Callable[[str], object]] = None,
    ) -> None:
        self._original_dir = (original_dir or ORIGINAL_DATA_DIR).resolve()
        if optimized_dir is not None:
            self._optimized_dir: Optional[Path] = optimized_dir.resolve()
        elif original_dir is None:
            self._optimized_dir = OPTIMIZED_DATA_DIR.resolve()
        else:
            # Изоляция тестов с временным original_dir от реальной папки data/optimized/
            self._optimized_dir = None

        self._use_optimized = bool(use_optimized)
        self._on_raster_invalidated = on_raster_invalidated
        self._lock = threading.Lock()
        self._cache: dict[str, CatalogEntry] = {}

    @property
    def original_dir(self) -> Path:
        return self._original_dir

    @property
    def optimized_dir(self) -> Optional[Path]:
        return self._optimized_dir

    @property
    def use_optimized(self) -> bool:
        return self._use_optimized

    def _load_manifest(self) -> dict[str, _ManifestDecision]:
        if not self._use_optimized or self._optimized_dir is None:
            return {}

        opt_root = self._optimized_dir
        manifest_path = opt_root / OPTIMIZED_MANIFEST_FILENAME
        try:
            if not manifest_path.is_file():
                return {}
            resolved_manifest = manifest_path.resolve(strict=True)
            if not resolved_manifest.is_relative_to(opt_root):
                return {}
            raw = json.loads(resolved_manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}

        if not isinstance(raw, dict):
            return {}

        mapping = raw.get("items") if isinstance(raw.get("items"), dict) else raw
        decisions: dict[str, _ManifestDecision] = {}

        for raster_id, meta in mapping.items():
            if not isinstance(raster_id, str) or not isinstance(meta, dict):
                continue
            if meta.get("verified") is not True:
                continue

            raw_rel = (
                meta.get("path")
                or meta.get("optimized_path")
                or meta.get("optimized_rel_path")
            )
            if not isinstance(raw_rel, str) or not raw_rel.strip():
                decisions[raster_id] = _ManifestDecision(
                    path=None,
                    warning="Оптимизированная запись в manifest некорректна; используется исходный файл.",
                    token="invalid:empty",
                )
                continue

            rel_candidate = Path(raw_rel)
            if rel_candidate.is_absolute() or raw_rel.startswith(("/", "\\")):
                decisions[raster_id] = _ManifestDecision(
                    path=None,
                    warning="Небезопасный путь оптимизированного файла отклонён; используется исходный файл.",
                    token="invalid:abs",
                )
                continue

            candidate = opt_root / rel_candidate
            try:
                if not candidate.is_file():
                    decisions[raster_id] = _ManifestDecision(
                        path=None,
                        warning="Оптимизированный файл отсутствует; используется исходный файл.",
                        token=f"missing:{raw_rel}",
                    )
                    continue
                resolved = candidate.resolve(strict=True)
                if (
                    not resolved.is_relative_to(opt_root)
                    or resolved.suffix.lower() not in TIFF_SUFFIXES
                ):
                    decisions[raster_id] = _ManifestDecision(
                        path=None,
                        warning="Небезопасный путь оптимизированного файла отклонён; используется исходный файл.",
                        token="invalid:outside",
                    )
                    continue
                st = resolved.stat()
                decisions[raster_id] = _ManifestDecision(
                    path=resolved,
                    warning=None,
                    token=f"opt:{resolved.name}:{st.st_size}:{st.st_mtime_ns}",
                )
            except OSError:
                decisions[raster_id] = _ManifestDecision(
                    path=None,
                    warning="Не удалось открыть оптимизированный файл; используется исходный файл.",
                    token=f"error:{raw_rel}",
                )

        return decisions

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

    def _build_entry(
        self,
        raster_id: str,
        rel_path: str,
        orig_path: Path,
        decision: _ManifestDecision,
    ) -> CatalogEntry:
        orig_sidecars = _find_sidecars(orig_path, self._original_dir)
        orig_revision = _compute_revision(orig_path, orig_sidecars, source="original")

        opt_path = decision.path
        opt_sidecars: list[Path] = []
        opt_revision: Optional[str] = None
        if opt_path is not None and self._optimized_dir is not None:
            opt_sidecars = _find_sidecars(opt_path, self._optimized_dir)
            opt_revision = _compute_revision(
                opt_path,
                opt_sidecars,
                source="optimized",
                extra_files=[orig_path, *orig_sidecars],
            )

        state_fingerprint = f"{orig_revision}|{decision.token}|{opt_revision}"

        with self._lock:
            cached = self._cache.get(raster_id)
            if (
                cached is not None
                and cached.rel_path == rel_path
                and cached.state_fingerprint == state_fingerprint
            ):
                return cached

        fallback_warning = decision.warning

        # 1. Пытаемся активировать verified COG, если он указан в manifest
        if opt_path is not None and opt_revision is not None:
            try:
                opt_details, opt_styles, opt_alpha = read_raster_bundle(
                    path=opt_path,
                    raster_id=raster_id,
                    revision=opt_revision,
                    source="optimized",
                )
                mismatch = _verify_optimized_matches_original(orig_path, opt_details)
                if mismatch is None:
                    # Сохраняем логическое имя исходного файла
                    opt_details = opt_details.model_copy(
                        update={"name": orig_path.name}
                    )
                    return CatalogEntry(
                        raster_id=raster_id,
                        rel_path=rel_path,
                        path=opt_path,
                        revision=opt_revision,
                        details=opt_details,
                        styles=opt_styles,
                        summary=_summary_from_details(opt_details),
                        alpha_band_index=opt_alpha,
                        state_fingerprint=state_fingerprint,
                    )
                fallback_warning = (
                    f"{mismatch} Выполнен откат на исходный файл."
                )
            except RasterReadError:
                fallback_warning = (
                    "Не удалось прочитать оптимизированный COG; выполнен откат на исходный файл."
                )

        # 2. Базовый путь / fallback: чтение исходного файла из data/original/
        size_bytes: Optional[int] = None
        try:
            size_bytes = orig_path.stat().st_size
        except OSError:
            size_bytes = None

        if orig_revision is None:
            err_msg = "Не удалось прочитать файл растра."
            summary = RasterSummary(
                id=raster_id,
                name=orig_path.name,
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
                path=orig_path,
                revision=None,
                details=None,
                styles=None,
                summary=summary,
                read_error=err_msg,
                state_fingerprint=state_fingerprint,
            )

        try:
            details, styles, alpha_band_index = read_raster_bundle(
                path=orig_path,
                raster_id=raster_id,
                revision=orig_revision,
                source="original",
            )
            if fallback_warning:
                details = _append_warning(details, fallback_warning)
            return CatalogEntry(
                raster_id=raster_id,
                rel_path=rel_path,
                path=orig_path,
                revision=orig_revision,
                details=details,
                styles=styles,
                summary=_summary_from_details(details),
                alpha_band_index=alpha_band_index,
                state_fingerprint=state_fingerprint,
            )
        except RasterReadError as exc:
            err_msg = str(exc) or "Не удалось прочитать метаданные GeoTIFF."
            summary = RasterSummary(
                id=raster_id,
                name=orig_path.name,
                status="error",
                kind=None,
                size_bytes=size_bytes,
                bounds_wgs84=None,
                revision=orig_revision,
                default_style_id=None,
                error=ErrorDetail(code="READ_FAILED", message=err_msg),
            )
            return CatalogEntry(
                raster_id=raster_id,
                rel_path=rel_path,
                path=orig_path,
                revision=orig_revision,
                details=None,
                styles=None,
                summary=summary,
                read_error=err_msg,
                state_fingerprint=state_fingerprint,
            )

    def _refresh_snapshot(self) -> dict[str, CatalogEntry]:
        files = self._scan_files()
        manifest = self._load_manifest()
        default_decision = _ManifestDecision()

        snapshot: dict[str, CatalogEntry] = {}
        for raster_id, rel_path, path in files:
            decision = manifest.get(raster_id, default_decision)
            snapshot[raster_id] = self._build_entry(
                raster_id, rel_path, path, decision
            )

        invalidated_ids: list[str] = []
        with self._lock:
            old_cache = self._cache
            for rid, old_entry in old_cache.items():
                new_entry = snapshot.get(rid)
                if new_entry is None or new_entry.revision != old_entry.revision:
                    invalidated_ids.append(rid)
            self._cache = snapshot

        if self._on_raster_invalidated is not None:
            for rid in invalidated_ids:
                self._on_raster_invalidated(rid)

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