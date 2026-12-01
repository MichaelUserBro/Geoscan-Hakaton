import gray from "../assets/legend/gray.png";
import inferno from "../assets/legend/inferno.png";
import terrain from "../assets/legend/terrain.png";
import viridis from "../assets/legend/viridis.png";
import type { AppliedRasterSnapshot } from "../cesium/layers";
import type { RasterBand } from "../services/api";

// Each 256×1 color strip stores COLORMAP_LUTS from backend/app/gis/renderer.py.
// Pixel x is the RGB entry at index x, with no interpolation in the asset.
const colormapStrips = { inferno, terrain, viridis };
const rgbComponents = ["R", "G", "B"] as const;

function nativeGrayStretch(band: RasterBand | undefined) {
  // A preset with null stretch can use the native byte range. Show it only
  // when the band's API metadata confirms the same range.
  return band?.dtype === "uint8" && band.stretch?.[0] === 0 && band.stretch[1] === 255
    ? band.stretch
    : undefined;
}

export function renderRasterLegend(container: HTMLElement, applied: AppliedRasterSnapshot | null): void {
  container.replaceChildren();
  container.hidden = applied === null;
  if (!applied) return;

  const { style, details } = applied;
  const preset = "id" in style ? style : undefined;
  const channel = style.bands[0];
  let label = preset?.label || preset?.id || "Ручной RGB";
  if (!preset && style.mode === "gray") label = `Канал №${channel} · серый`;

  const heading = document.createElement("h3");
  heading.textContent = `Легенда · ${label}`;
  container.append(heading);

  if (style.mode === "rgb") {
    const channels = document.createElement("ul");
    channels.className = "catalog-legend-channels";
    for (const [index, component] of rgbComponents.entries()) {
      const item = document.createElement("li");
      item.dataset.component = component;
      item.textContent = `${component} · №${style.bands[index]}`;
      channels.append(item);
    }
    container.append(channels);
    return;
  }

  if (style.mode === "palette") {
    const description = document.createElement("p");
    description.textContent = `Встроенная палитра TIFF · канал №${channel}. Цветовые образцы недоступны.`;
    container.append(description);
    return;
  }

  const scale = document.createElement("img");
  scale.className = "catalog-legend-scale";
  scale.src = style.mode === "gray" ? gray : colormapStrips[preset?.colormap ?? "viridis"];
  scale.alt = "";
  container.append(scale);

  const band = details.bands.find((candidate) => candidate.index === channel);
  const legend = preset?.legend;
  const stretch = preset ? preset.stretch?.[0] ?? nativeGrayStretch(band) : band?.stretch;
  const range = legend ? [legend.min, legend.max] : stretch;
  if (!range) return;
  const [min, max] = range;
  if (!Number.isFinite(min) || !Number.isFinite(max) || min >= max) return;

  const unit = legend?.unit?.trim() || band?.unit?.trim();
  const bounds = document.createElement("p");
  bounds.className = "catalog-legend-bounds";
  for (const value of [min, max]) {
    const text = document.createElement("span");
    text.textContent = unit ? `${value} ${unit}` : String(value);
    bounds.append(text);
  }
  container.append(bounds);
}
