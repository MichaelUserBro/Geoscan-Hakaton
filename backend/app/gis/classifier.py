from typing import Optional

from app.models.rasters import (
    BandInfo,
    ColormapName,
    RasterDetails,
    RasterKind,
    RasterStylesResponse,
    StyleItem,
    StyleLegend,
)

COLORMAP_PRESETS: tuple[tuple[str, str, ColormapName], ...] = (
    ("viridis", "Цветовая шкала (Viridis)", "viridis"),
    ("terrain", "Цветовая шкала (Terrain)", "terrain"),
    ("inferno", "Цветовая шкала (Inferno)", "inferno"),
)


def classify_raster(
    band_count: int,
    color_interps: list[Optional[str]],
    has_colormap: bool,
    alpha_band_index: Optional[int] = None,
) -> RasterKind:
    if band_count <= 0:
        return "unknown"

    ci_set = {ci for ci in color_interps if ci}
    if {"red", "green", "blue"}.issubset(ci_set):
        return "rgba" if alpha_band_index is not None else "rgb"

    if band_count == 1 and color_interps[0] == "palette" and has_colormap:
        return "palette"

    if band_count == 1:
        return "scalar"

    if band_count == 2 and "gray" in ci_set and alpha_band_index is not None:
        return "scalar"

    return "multiband"


def _append_scalar_presets(items: list[StyleItem], band: BandInfo) -> None:
    if band.stretch is None:
        return

    lo, hi = band.stretch
    items.append(
        StyleItem(
            id="gray",
            label=f"Канал {band.index} — серый",
            mode="gray",
            bands=[band.index],
            stretch=[[lo, hi]],
            colormap=None,
            legend=None,
        )
    )
    for preset_id, label, cmap in COLORMAP_PRESETS:
        items.append(
            StyleItem(
                id=preset_id,
                label=label,
                mode="color",
                bands=[band.index],
                stretch=[[lo, hi]],
                colormap=cmap,
                legend=StyleLegend(min=lo, max=hi, unit=band.unit),
            )
        )


def build_styles(
    details: RasterDetails,
    has_colormap: bool = False,
    alpha_band_index: Optional[int] = None,
) -> RasterStylesResponse:
    bands = details.bands or []
    non_alpha = [b for b in bands if b.index != alpha_band_index]
    valid_non_alpha = [b for b in non_alpha if b.stretch is not None]

    items: list[StyleItem] = []
    allow_custom_bands = False

    if details.kind in ("rgb", "rgba"):
        by_ci = {b.color_interp: b for b in non_alpha if b.color_interp}
        r_band = by_ci.get("red")
        g_band = by_ci.get("green")
        b_band = by_ci.get("blue")

        if (
            r_band is not None
            and g_band is not None
            and b_band is not None
            and r_band.stretch is not None
            and g_band.stretch is not None
            and b_band.stretch is not None
        ):
            all_uint8 = all(b.dtype == "uint8" for b in (r_band, g_band, b_band))
            rgb_stretch = (
                None if all_uint8 else [r_band.stretch, g_band.stretch, b_band.stretch]
            )
            items.append(
                StyleItem(
                    id="rgb",
                    label="RGB",
                    mode="rgb",
                    bands=[r_band.index, g_band.index, b_band.index],
                    stretch=rgb_stretch,
                    colormap=None,
                    legend=None,
                )
            )

        if valid_non_alpha:
            first = valid_non_alpha[0]
            first_stretch = None if first.dtype == "uint8" else [first.stretch]
            items.append(
                StyleItem(
                    id="gray",
                    label=f"Канал {first.index} — серый",
                    mode="gray",
                    bands=[first.index],
                    stretch=first_stretch,
                    colormap=None,
                    legend=None,
                )
            )
        allow_custom_bands = len(valid_non_alpha) >= 1

    elif details.kind == "palette" and has_colormap and bands:
        items.append(
            StyleItem(
                id="palette",
                label="Палитра",
                mode="palette",
                bands=[bands[0].index],
                stretch=None,
                colormap=None,
                legend=None,
            )
        )
        allow_custom_bands = False

    else:
        if valid_non_alpha:
            _append_scalar_presets(items, valid_non_alpha[0])
        allow_custom_bands = len(valid_non_alpha) >= 1

    default_style_id = items[0].id if items else None
    return RasterStylesResponse(
        default_style_id=default_style_id,
        items=items,
        allow_custom_bands=allow_custom_bands,
        revision=details.revision or "",
    )