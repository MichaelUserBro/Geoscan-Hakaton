import type { RasterLayerSelection } from "../cesium/layers";
import {
  ApiError,
  apiClient,
  stylesMatchDetails,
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

interface ActiveRaster {
  summary: RasterSummary;
  button: HTMLButtonElement;
  request: AbortController;
  details: RasterDetails | null;
  styles: RasterStylesResponse | null;
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

function createStatus(): HTMLParagraphElement {
  const element = document.createElement("p");
  element.className = "catalog-status";
  element.setAttribute("role", "status");
  return element;
}

function createRetryButton(label: string): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "catalog-retry";
  button.textContent = label;
  button.hidden = true;
  return button;
}

export function createRasterCatalog(
  showLayer: (selection: RasterLayerSelection) => void,
): { element: HTMLElement; dispose(): void } {
  const element = document.createElement("aside");
  element.className = "raster-catalog";
  element.setAttribute("aria-labelledby", "raster-catalog-title");

  const title = document.createElement("h2");
  title.id = "raster-catalog-title";
  title.textContent = "Каталог растров";
  const catalogStatus = createStatus();
  const catalogRetry = createRetryButton("Повторить загрузку каталога");
  const list = document.createElement("ul");
  list.className = "catalog-list";

  const selection = document.createElement("section");
  selection.className = "catalog-selection";
  selection.hidden = true;
  const selectionTitle = document.createElement("h3");
  const detailsStatus = createStatus();
  const detailsRetry = createRetryButton("Повторить загрузку сведений");
  const stylesStatus = createStatus();
  const layerStatus = createStatus();
  selection.append(selectionTitle, detailsStatus, detailsRetry, stylesStatus, layerStatus);
  element.append(title, catalogStatus, catalogRetry, list, selection);

  let catalogRequest: AbortController | null = null;
  let active: ActiveRaster | null = null;

  async function loadCatalog(): Promise<void> {
    catalogRequest?.abort();
    active?.request.abort();
    active = null;
    selection.hidden = true;
    list.replaceChildren();

    const request = new AbortController();
    catalogRequest = request;
    catalogStatus.textContent = "Загрузка каталога…";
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
        });

        const name = document.createElement("span");
        name.className = "catalog-raster-name";
        name.textContent = raster.name;
        const status = document.createElement("span");
        status.className = "catalog-raster-status";
        status.textContent = rasterStatusLabels[raster.status];
        button.append(name, status);
        row.append(button);
        rows.append(row);
      }

      list.replaceChildren(rows);
      catalogStatus.textContent = items.length === 0 ? "В каталоге нет растров." : "";
    } catch (error) {
      if (request.signal.aborted) return;
      catalogStatus.textContent = errorMessage(error, "Не удалось загрузить каталог растров.");
      catalogRetry.hidden = false;
    }
  }

  function renderReadyDetails(details: ReadyRasterDetails): void {
    detailsStatus.textContent = `${details.width} × ${details.height} · Каналов: ${details.band_count} · ${details.crs}`;
  }

  function renderStyles(styles: RasterStylesResponse): void {
    stylesStatus.textContent = styles.items.length === 0
      ? "В каталоге стилей нет готовых пресетов."
      : `Доступно стилей: ${styles.items.length}`;
  }

  async function selectRaster(summary: RasterSummary, button: HTMLButtonElement): Promise<void> {
    active?.request.abort();
    active?.button.setAttribute("aria-pressed", "false");

    const current: ActiveRaster = {
      summary,
      button,
      request: new AbortController(),
      details: null,
      styles: null,
    };
    active = current;
    const { signal } = current.request;
    button.setAttribute("aria-pressed", "true");
    selectionTitle.textContent = summary.name;
    detailsStatus.textContent = "Загрузка сведений…";
    detailsRetry.hidden = true;
    stylesStatus.textContent = "";
    layerStatus.textContent = "";
    selection.hidden = false;

    try {
      const details = await apiClient.getRasterDetails(summary.id, signal);
      if (signal.aborted) return;
      if (details?.id !== summary.id || (details.status !== "ready" && details.status !== "unsupported")) {
        throw new ApiError("API вернул некорректные сведения о растре.", null);
      }
      current.details = details;
    } catch (error) {
      if (signal.aborted) return;
      detailsStatus.textContent = errorMessage(error, "Не удалось загрузить сведения о растре.");
      detailsRetry.hidden = false;
      return;
    }

    const { details } = current;
    if (details.status === "unsupported") {
      detailsStatus.textContent = details.error.message;
      return;
    }

    renderReadyDetails(details);
    stylesStatus.textContent = "Загрузка стилей…";
    try {
      const styles = await apiClient.getRasterStyles(summary.id, signal);
      if (signal.aborted) return;
      current.styles = styles;
    } catch (error) {
      if (signal.aborted) return;
      stylesStatus.textContent = error instanceof ApiError && error.status === 404
        ? "Слой недоступен. API не вернул стили для этого растра."
        : `Слой недоступен. ${errorMessage(error, "Не удалось загрузить стили.")}`;
      return;
    }

    if (!stylesMatchDetails(details, current.styles)) {
      current.styles = null;
      stylesStatus.textContent = "Слой недоступен. Метаданные и стили растра не согласованы.";
      return;
    }

    renderStyles(current.styles);
    if (
      summary.status !== "ready" || summary.revision !== details.revision ||
      summary.default_style_id !== details.default_style_id
    ) {
      layerStatus.textContent = "Каталог растров изменился. Обновите его для подключения слоя.";
      catalogRetry.hidden = false;
      return;
    }

    showLayer({
      details,
      styles: current.styles,
      signal,
      reportStatus(message) {
        if (!signal.aborted) layerStatus.textContent = message;
      },
      updateSnapshot(updatedDetails, updatedStyles) {
        if (signal.aborted) return;
        current.details = updatedDetails;
        current.styles = updatedStyles;
        summary.kind = updatedDetails.kind;
        summary.size_bytes = updatedDetails.size_bytes;
        summary.bounds_wgs84 = updatedDetails.bounds_wgs84;
        summary.revision = updatedDetails.revision;
        summary.default_style_id = updatedDetails.default_style_id;
        renderReadyDetails(current.details);
        renderStyles(current.styles);
      },
    });
  }

  catalogRetry.addEventListener("click", () => void loadCatalog());
  detailsRetry.addEventListener("click", () => {
    if (active) void selectRaster(active.summary, active.button);
  });
  void loadCatalog();

  return {
    element,
    dispose() {
      catalogRequest?.abort();
      active?.request.abort();
      active = null;
    },
  };
}
