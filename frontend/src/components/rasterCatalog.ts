import {
  customDataBands,
  type AppliedRasterStyle,
  type RasterDisplaySettings,
  type RasterLayerControls,
  type RasterLayerSelection,
  type RasterStyleSelection,
} from "../cesium/layers";
import {
  ApiError,
  apiClient,
  stylesMatchDetails,
  type RasterBand,
  type RasterDetails,
  type RasterStylesResponse,
  type RasterSummary,
  type ReadyRasterDetails,
} from "../services/api";

const rasterStatusLabels: Record<RasterSummary["status"], string> = {
  ready: "Готов",
  unsupported: "Не поддерживается",
  error: "Ошибка чтения",
};

const statusLabels = {
  info: "Информация",
  loading: "Загрузка",
  warning: "Предупреждение",
  error: "Ошибка",
};

type StatusKind = keyof typeof statusLabels;

const noData = "Нет данных";
const byteCountFormat = new Intl.NumberFormat("ru-RU");
const fileSizeFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const fileSizeUnits = ["КБ", "МБ", "ГБ"];

interface ActiveRaster {
  summary: RasterSummary;
  button: HTMLButtonElement;
  request: AbortController;
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

function createStatus(section: string) {
  const element = document.createElement("p");
  element.className = "catalog-status";
  element.setAttribute("role", "status");

  return {
    element,
    set(kind: StatusKind, message: string): void {
      const label = document.createElement("strong");
      label.textContent = `${statusLabels[kind]} · ${section}`;
      element.dataset.kind = kind;
      element.replaceChildren(label, ` — ${message}`);
    },
    clear(): void {
      delete element.dataset.kind;
      element.replaceChildren();
    },
  };
}

function createRetryButton(label: string): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "catalog-retry";
  button.textContent = label;
  button.hidden = true;
  return button;
}

function metadataValue(value: string | number | null | undefined): string {
  return value == null || value === "" ? noData : String(value);
}

function formatFileSize(bytes: RasterDetails["size_bytes"]): string {
  if (bytes == null) return noData;
  const exact = `${byteCountFormat.format(bytes)} байт`;
  if (bytes < 1000) return exact;

  let size = bytes / 1000;
  let unit = 0;
  while (size >= 1000 && unit < fileSizeUnits.length - 1) {
    size /= 1000;
    unit++;
  }
  return `${fileSizeFormat.format(size)} ${fileSizeUnits[unit]} (${exact})`;
}

function createBandTable(bands: RasterBand[]): HTMLTableElement {
  const table = document.createElement("table");
  table.className = "catalog-band-table";
  table.setAttribute("aria-label", "Сведения по каналам");
  const header = table.createTHead().insertRow();
  for (const label of ["№", "Тип", "Цвет", "NoData"]) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = label;
    header.append(cell);
  }
  const body = table.createTBody();
  for (const band of bands) {
    const row = body.insertRow();
    for (const value of [band.index, band.dtype, band.color_interp, band.nodata]) {
      row.insertCell().textContent = metadataValue(value);
    }
  }

  return table;
}

function renderRasterMetadata(container: HTMLElement, details: RasterDetails): void {
  const fields = document.createElement("dl");
  fields.className = "catalog-metadata-fields";

  const dimensions = details.width == null && details.height == null
    ? noData
    : `${metadataValue(details.width)} × ${metadataValue(details.height)}`;
  const bounds = details.bounds_wgs84;
  const formattedBounds = Array.isArray(bounds) && bounds.length === 4
    ? ["Запад", "Юг", "Восток", "Север"].map((label, index) => {
        const coordinate = bounds[index];
        return `${label} ${Number.isFinite(coordinate) ? `${coordinate}°` : noData}`;
      }).join(" · ")
    : noData;
  const entries = [
    ["Размеры, пикс.", dimensions],
    ["Размер файла", formatFileSize(details.size_bytes)],
    ["Исходная CRS", metadataValue(details.crs)],
    ["Класс", metadataValue(details.kind)],
    ["Число каналов", metadataValue(details.band_count)],
    ["Границы WGS 84", formattedBounds],
  ];
  for (const [label, text] of entries) {
    const term = document.createElement("dt");
    term.textContent = label;
    const value = document.createElement("dd");
    value.textContent = text;
    fields.append(term, value);
  }
  const channels = document.createElement("section");
  const channelsTitle = document.createElement("h3");
  channelsTitle.textContent = "Каналы";
  const alphaChannels = (details.bands ?? [])
    .filter((band) => band.color_interp === "alpha")
    .map((band) => band.index == null ? noData : `№ ${band.index}`);
  const alpha = document.createElement("p");
  alpha.textContent = `Подтверждённый альфа-канал — ${alphaChannels.join(", ") || noData}`;
  channels.append(channelsTitle, alpha);
  if (details.bands?.length) {
    channels.append(createBandTable(details.bands));
  } else {
    const empty = document.createElement("p");
    empty.textContent = noData;
    channels.append(empty);
  }

  container.replaceChildren(fields, channels);
}

function appliedStyleLabel(style: AppliedRasterStyle): string {
  if ("id" in style) return style.label || style.id;
  if (style.mode === "gray") return `Канал №${style.bands[0]} · серый`;
  const [red, green, blue] = style.bands;
  return `RGB · R №${red}, G №${green}, B №${blue}`;
}

function renderRasterLegend(container: HTMLElement, style: AppliedRasterStyle | null): void {
  container.replaceChildren();
  container.hidden = style === null;
  if (!style) return;

  const heading = document.createElement("h3");
  heading.textContent = `Легенда · ${appliedStyleLabel(style)}`;
  container.append(heading);

  if (!("id" in style) || style.mode === "rgb") return;
  const { legend, colormap } = style;
  const details: string[] = [];
  if (legend && Number.isFinite(legend.min) && Number.isFinite(legend.max) && legend.min <= legend.max) {
    const unit = typeof legend.unit === "string" ? legend.unit.trim() : "";
    details.push(`Диапазон ${legend.min} – ${legend.max}${unit ? ` ${unit}` : ""}`);
  }
  if (colormap) details.push(`Палитра ${colormap}`);
  if (details.length) {
    const description = document.createElement("p");
    description.textContent = details.join(" · ");
    container.append(description);
  }
}

function createLayerControls(
  signal: AbortSignal,
  settings: RasterDisplaySettings,
  getLayer: () => RasterLayerControls | undefined,
  clearSelection: () => void,
) {
  const element = document.createElement("div");
  element.className = "catalog-layer-controls";

  const visibilityLabel = document.createElement("label");
  visibilityLabel.className = "catalog-visibility";
  const visibility = document.createElement("input");
  visibility.type = "checkbox";
  visibility.checked = settings.visible;
  visibility.disabled = true;
  visibilityLabel.append(visibility, "Показывать слой");

  const opacityLabel = document.createElement("label");
  opacityLabel.className = "catalog-opacity";
  const opacity = document.createElement("input");
  opacity.type = "range";
  opacity.min = "0";
  opacity.max = "1";
  opacity.step = "0.01";
  opacity.value = String(settings.opacity);
  opacity.disabled = true;
  const percentage = document.createElement("span");
  percentage.setAttribute("aria-hidden", "true");
  opacityLabel.append("Непрозрачность", percentage, opacity);

  const flyTo = document.createElement("button");
  flyTo.type = "button";
  flyTo.className = "catalog-fly-to";
  flyTo.textContent = "К слою";
  flyTo.disabled = true;

  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "catalog-remove-layer";
  remove.textContent = "Убрать слой";

  function renderOpacityLabel(value: number): void {
    const label = `${Math.round(value * 100)}%`;
    percentage.textContent = label;
    opacity.setAttribute("aria-valuetext", label);
  }

  renderOpacityLabel(settings.opacity);
  visibility.addEventListener("change", () => {
    if (!visibility.disabled) getLayer()?.setVisible(visibility.checked);
  }, { signal });
  opacity.addEventListener("input", () => {
    if (opacity.disabled) return;
    const alpha = opacity.valueAsNumber;
    renderOpacityLabel(alpha);
    getLayer()?.setOpacity(alpha);
  }, { signal });
  flyTo.addEventListener("click", () => getLayer()?.flyTo(), { signal });
  remove.addEventListener("click", clearSelection, { signal });

  element.append(visibilityLabel, flyTo, opacityLabel, remove);
  return {
    element,
    updateAvailability(layerAvailable: boolean, canFlyTo: boolean) {
      visibility.disabled = !layerAvailable;
      opacity.disabled = !layerAvailable;
      flyTo.disabled = !canFlyTo;
    },
  };
}

function styleOption(value: string, text: string): HTMLOptionElement {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = text;
  return option;
}

function createStyleControls(signal: AbortSignal, selectStyle: (style: RasterStyleSelection) => void) {
  const element = document.createElement("div");
  element.className = "catalog-style-controls";
  element.hidden = true;

  const styleLabel = document.createElement("label");
  const styleSelect = document.createElement("select");
  styleSelect.disabled = true;
  styleLabel.append("Стиль", styleSelect);

  const manual = document.createElement("fieldset");
  manual.className = "catalog-manual-bands";
  manual.hidden = true;
  const legend = document.createElement("legend");
  legend.textContent = "Каналы";
  const inputs = document.createElement("div");
  inputs.className = "catalog-band-inputs";
  const apply = document.createElement("button");
  apply.type = "button";
  apply.className = "catalog-apply-bands";
  apply.textContent = "Применить каналы";
  manual.append(legend, inputs, apply);
  element.append(styleLabel, manual);

  let bands: RasterBand[] = [];
  let bandSelects: HTMLSelectElement[] = [];

  function updateApply(): void {
    apply.disabled = manual.disabled || !bandSelects.length || bandSelects.some((select) => !select.value);
  }

  function renderBandSelects(indices: number[] = []): void {
    const mode = styleSelect.value;
    const labels = mode === "gray" ? ["Gray"] : mode === "rgb" ? ["R", "G", "B"] : [];
    manual.hidden = labels.length === 0;
    inputs.replaceChildren();
    bandSelects = labels.map((label, position) => {
      const field = document.createElement("label");
      const select = document.createElement("select");
      select.append(styleOption("", "Выбрать канал"));
      for (const band of bands) {
        const interpretation = band.color_interp && band.color_interp !== "undefined" ? ` · ${band.color_interp}` : "";
        select.append(styleOption(String(band.index), `№ ${band.index}${interpretation}`));
      }
      select.value = String(indices[position] ?? "");
      field.append(label, select);
      inputs.append(field);
      return select;
    });
    updateApply();
  }

  styleSelect.addEventListener("change", () => {
    if (styleSelect.disabled) return;
    renderBandSelects();
    if (styleSelect.value.startsWith("preset:")) {
      selectStyle({ mode: "preset", id: styleSelect.value.slice("preset:".length) });
    }
  }, { signal });
  inputs.addEventListener("change", updateApply, { signal });
  apply.addEventListener("click", () => {
    if (apply.disabled) return;
    const [first, second, third] = bandSelects.map((select) => Number(select.value));
    if (styleSelect.value === "gray") selectStyle({ mode: "gray", bands: [first] });
    if (styleSelect.value === "rgb") selectStyle({ mode: "rgb", bands: [first, second, third] });
  }, { signal });

  return {
    element,
    setEnabled(enabled: boolean) {
      styleSelect.disabled = !enabled || element.hidden === true;
      manual.disabled = styleSelect.disabled;
      updateApply();
    },
    render(details: ReadyRasterDetails, styles: RasterStylesResponse, selected: RasterStyleSelection | null) {
      bands = customDataBands(details, styles);
      const placeholder = styleOption("", "Выберите стиль");
      placeholder.disabled = true;
      styleSelect.replaceChildren(placeholder);
      for (const preset of styles.items) {
        if (preset?.id) styleSelect.append(styleOption(`preset:${preset.id}`, preset.label));
      }
      if (bands.length) styleSelect.append(styleOption("gray", "Gray · вручную"), styleOption("rgb", "RGB · вручную"));
      element.hidden = styleSelect.options.length === 1;
      styleSelect.value = selected?.mode === "preset" ? `preset:${selected.id}` : selected?.mode ?? "";
      renderBandSelects(selected?.mode === "preset" ? [] : selected?.bands);
    },
  };
}

export function createRasterCatalog(
  showLayer: (selection: RasterLayerSelection) => RasterLayerControls,
): { element: HTMLElement; dispose(): void } {
  const element = document.createElement("aside");
  element.className = "raster-catalog";
  element.setAttribute("aria-label", "Растры");

  const catalogSection = document.createElement("section");
  catalogSection.className = "catalog-section";
  const title = document.createElement("h2");
  title.textContent = "Каталог растров";
  title.tabIndex = -1;
  const catalogStatus = createStatus("Каталог");
  const catalogRetry = createRetryButton("Повторить загрузку каталога");
  const list = document.createElement("ul");
  list.className = "catalog-list";
  catalogSection.append(title, catalogStatus.element, catalogRetry, list);

  const selection = document.createElement("section");
  selection.className = "catalog-selection";
  selection.hidden = true;
  const selectionTitle = document.createElement("h2");
  selectionTitle.className = "catalog-selection-title";
  selectionTitle.tabIndex = -1;
  const selectionLabel = document.createElement("span");
  selectionLabel.className = "catalog-selection-label";
  selectionLabel.textContent = "Выбранный растр";
  const selectionName = document.createElement("span");
  selectionTitle.append(selectionLabel, " ", selectionName);
  const detailsStatus = createStatus("Метаданные");
  const detailsRetry = createRetryButton("Повторить загрузку сведений");
  const stylesStatus = createStatus("Стили");
  const layerStatus = createStatus("Слой");
  const layerControls = document.createElement("div");
  const styleLegend = document.createElement("section");
  styleLegend.className = "catalog-legend";
  styleLegend.hidden = true;

  const warnings = document.createElement("section");
  warnings.className = "catalog-warnings";
  warnings.hidden = true;
  const warningsTitle = document.createElement("h3");
  warningsTitle.textContent = "Предупреждения";
  const warningList = document.createElement("ul");
  warnings.append(warningsTitle, warningList);

  const metadataDetails = document.createElement("details");
  metadataDetails.className = "catalog-disclosure";
  metadataDetails.hidden = true;
  const metadataTitle = document.createElement("summary");
  metadataTitle.textContent = "Метаданные";
  const metadata = document.createElement("div");
  metadata.className = "catalog-metadata";
  metadataDetails.append(metadataTitle, metadata);

  selection.append(selectionTitle, layerControls, warnings, detailsStatus.element, detailsRetry, metadataDetails);
  element.append(selection, catalogSection);

  const rasterSettings = new Map<string, RasterDisplaySettings>();
  const lifetime = new AbortController();
  let catalogRequest: AbortController | null = null;
  let active: ActiveRaster | null = null;

  function clearSelection(): void {
    if (!active) return;
    const previous = active;
    active = null;
    previous.request.abort();
    previous.button.setAttribute("aria-pressed", "false");
    selection.hidden = true;
    selectionName.textContent = "";
    detailsStatus.clear();
    stylesStatus.clear();
    layerStatus.clear();
    detailsRetry.hidden = true;
    layerControls.replaceChildren();
    renderRasterLegend(styleLegend, null);
    warnings.hidden = true;
    warningList.replaceChildren();
    metadataDetails.open = false;
    metadataDetails.hidden = true;
    metadata.replaceChildren();
  }

  async function loadCatalog(): Promise<void> {
    catalogRequest?.abort();
    clearSelection();
    list.replaceChildren();

    const request = new AbortController();
    catalogRequest = request;
    catalogStatus.set("loading", "Запрашиваем список растров…");
    catalogRetry.hidden = true;

    try {
      const { items } = await apiClient.listRasters(request.signal);
      if (request.signal.aborted) return;

      const rows = document.createDocumentFragment();
      for (const raster of items) {
        const row = document.createElement("li");
        const button = document.createElement("button");
        button.type = "button";
        button.className = "catalog-raster";
        button.setAttribute("aria-pressed", "false");
        button.addEventListener("click", () => {
          void selectRaster(raster, button);
        }, { signal: request.signal });

        const name = document.createElement("span");
        name.className = "catalog-raster-name";
        name.textContent = raster.name;
        name.title = raster.name;
        const status = document.createElement("span");
        status.className = "catalog-raster-status";
        status.dataset.status = raster.status;
        status.textContent = rasterStatusLabels[raster.status];
        button.append(name, status);
        row.append(button);
        rows.append(row);
      }

      list.replaceChildren(rows);
      if (items.length) catalogStatus.clear();
      else catalogStatus.set("info", "В каталоге нет растров.");
    } catch (error) {
      if (request.signal.aborted) return;
      catalogStatus.set("error", errorMessage(error, "Не удалось загрузить каталог растров."));
      catalogRetry.hidden = false;
    }
  }

  async function selectRaster(summary: RasterSummary, button: HTMLButtonElement): Promise<void> {
    clearSelection();

    const current: ActiveRaster = {
      summary,
      button,
      request: new AbortController(),
    };
    active = current;
    const { signal } = current.request;
    const settings = rasterSettings.get(summary.id) ?? { style: null, visible: true, opacity: 1 };
    rasterSettings.set(summary.id, settings);
    let layer: RasterLayerControls | undefined;
    const controls = createLayerControls(signal, settings, () => layer, () => {
      clearSelection();
      button.focus();
    });
    const styleControls = createStyleControls(signal, (style) => layer?.selectStyle(style));
    layerControls.replaceChildren(layerStatus.element, controls.element, stylesStatus.element, styleControls.element, styleLegend);
    button.setAttribute("aria-pressed", "true");
    selectionName.textContent = summary.name;
    detailsStatus.set("loading", "Запрашиваем сведения о растре…");
    selection.hidden = false;
    selectionTitle.focus();

    function renderDetails(details: RasterDetails): void {
      if (signal.aborted) return;
      renderRasterMetadata(metadata, details);
      metadataDetails.hidden = false;
      const items = (details.warnings ?? []).map((warning) => {
        const item = document.createElement("li");
        item.textContent = warning;
        return item;
      });
      warningList.replaceChildren(...items);
      warnings.hidden = items.length === 0;
      if (details.status === "unsupported") {
        detailsStatus.set("warning", details.error?.message || "Растр не поддерживается.");
      } else {
        detailsStatus.clear();
      }
    }

    let details: RasterDetails;
    try {
      details = await apiClient.getRasterDetails(summary.id, signal);
      if (signal.aborted) return;
      if (details?.id !== summary.id || (details.status !== "ready" && details.status !== "unsupported")) {
        throw new ApiError("API вернул некорректные сведения о растре.", null);
      }
    } catch (error) {
      if (signal.aborted) return;
      detailsStatus.set("error", errorMessage(error, "Не удалось загрузить сведения о растре."));
      detailsRetry.hidden = false;
      return;
    }

    renderDetails(details);
    if (details.status === "unsupported") return;

    layer = showLayer({
      details,
      settings,
      signal,
      reportStatus(kind, message) {
        if (!signal.aborted) layerStatus.set(kind, message);
      },
      updateAvailability(layerAvailable, canFlyTo, stylesAvailable) {
        controls.updateAvailability(layerAvailable, canFlyTo);
        styleControls.setEnabled(stylesAvailable);
      },
      updateDetails: renderDetails,
      updateAppliedStyle(style) {
        if (!signal.aborted) renderRasterLegend(styleLegend, style);
      },
      updateSnapshot(updatedDetails, updatedStyles, style) {
        if (signal.aborted) return;
        summary.kind = updatedDetails.kind;
        summary.size_bytes = updatedDetails.size_bytes;
        summary.bounds_wgs84 = updatedDetails.bounds_wgs84;
        summary.revision = updatedDetails.revision;
        summary.default_style_id = updatedDetails.default_style_id;
        stylesStatus.clear();
        styleControls.render(updatedDetails, updatedStyles, style);
      },
    });
    stylesStatus.set("loading", "Запрашиваем стили растра…");
    let styles: RasterStylesResponse;
    try {
      styles = await apiClient.getRasterStyles(summary.id, signal);
      if (signal.aborted) return;
    } catch (error) {
      if (signal.aborted) return;
      stylesStatus.set("error", error instanceof ApiError && error.status === 404
        ? "API не вернул стили для этого растра."
        : errorMessage(error, "Не удалось загрузить стили."));
      return;
    }

    if (!stylesMatchDetails(details, styles)) {
      stylesStatus.set("error", "Метаданные и стили растра не согласованы.");
      return;
    }

    if (
      summary.status !== "ready" || summary.revision !== details.revision ||
      summary.default_style_id !== details.default_style_id
    ) {
      stylesStatus.clear();
      catalogStatus.set("warning", "Каталог растров изменился. Обновите его для подключения слоя.");
      catalogRetry.hidden = false;
      return;
    }

    layer.connect(styles);
  }

  catalogRetry.addEventListener("click", () => {
    void loadCatalog();
    title.focus();
  }, { signal: lifetime.signal });
  detailsRetry.addEventListener("click", () => {
    if (active) void selectRaster(active.summary, active.button);
  }, { signal: lifetime.signal });
  void loadCatalog();

  return {
    element,
    dispose() {
      lifetime.abort();
      catalogRequest?.abort();
      clearSelection();
      rasterSettings.clear();
    },
  };
}
