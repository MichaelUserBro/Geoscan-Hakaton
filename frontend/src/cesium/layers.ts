import {
  ImageryLayer,
  Math as CesiumMath,
  Rectangle,
  RequestErrorEvent,
  Resource,
  UrlTemplateImageryProvider,
  WebMercatorProjection,
  WebMercatorTilingScheme,
  type TileProviderError,
  type Viewer,
} from "cesium";
import {
  ApiError,
  apiClient,
  readErrorDetail,
  stylesMatchDetails,
  type RasterBand,
  type RasterDetails,
  type RasterStylesResponse,
  type ReadyRasterDetails,
} from "../services/api";

export type RasterStyleSelection =
  | { mode: "preset"; id: string }
  | { mode: "gray"; bands: [number] }
  | { mode: "rgb"; bands: [number, number, number] };

export interface RasterLayerSelection {
  details: ReadyRasterDetails;
  signal: AbortSignal;
  reportStatus(message: string): void;
  updateAvailability(layerAvailable: boolean, canFlyTo: boolean, stylesAvailable: boolean): void;
  updateDetails(details: RasterDetails): void;
  updateSnapshot(details: ReadyRasterDetails, styles: RasterStylesResponse, style: RasterStyleSelection | null): void;
}

export interface RasterLayerControls {
  connect(styles: RasterStylesResponse): void;
  selectStyle(style: RasterStyleSelection): void;
  setVisible(visible: boolean): void;
  setOpacity(opacity: number): void;
  flyTo(): void;
}

interface MountedLayer {
  layer: ImageryLayer;
  provider: UrlTemplateImageryProvider;
  tileLoaded: boolean;
  unsubscribe(): void;
}

class RasterImageryLayer extends ImageryLayer {
  override isBaseLayer(): boolean {
    // Cesium stretches the edges of the bottom layer to fill the globe.
    return false;
  }
}

class RasterImageryProvider extends UrlTemplateImageryProvider {
  constructor(options: UrlTemplateImageryProvider.ConstructorOptions, private readonly onTileLoaded: () => void) {
    super(options);
  }

  override requestImage(...args: Parameters<UrlTemplateImageryProvider["requestImage"]>) {
    return super.requestImage(...args)?.then((image) => {
      if (image) this.onTileLoaded();
      return image;
    });
  }
}

export function customDataBands(details: ReadyRasterDetails, styles: RasterStylesResponse): RasterBand[] {
  if (!styles.allow_custom_bands || !Array.isArray(details.bands)) return [];
  return details.bands.filter((band) =>
    band && Number.isInteger(band.index) && band.index >= 1 && band.color_interp !== "alpha"
  );
}

function styleAvailable(style: RasterStyleSelection, details: ReadyRasterDetails, styles: RasterStylesResponse): boolean {
  if (style.mode === "preset") return styles.items.some((preset) => preset?.id === style.id);

  const bands = customDataBands(details, styles);
  return style.bands.length === (style.mode === "gray" ? 1 : 3) &&
    style.bands.every((index) => bands.some((band) => band.index === index));
}

function rasterRectangle(details: ReadyRasterDetails): Rectangle | undefined {
  const bounds = details.bounds_wgs84;
  if (!Array.isArray(bounds) || bounds.length !== 4 || !bounds.every(Number.isFinite)) {
    return undefined;
  }

  const [west, south, east, north] = bounds;
  const maxLatitude = CesiumMath.toDegrees(WebMercatorProjection.MaximumLatitude);
  const clippedSouth = Math.max(south, -maxLatitude);
  const clippedNorth = Math.min(north, maxLatitude);
  if (
    west < -180 || east > 180 || west >= east ||
    south < -90 || north > 90 || clippedSouth >= clippedNorth
  ) {
    return undefined;
  }
  return Rectangle.fromDegrees(west, clippedSouth, east, clippedNorth);
}

async function readTileError(cause: unknown): Promise<ApiError> {
  if (!(cause instanceof RequestErrorEvent) || !cause.statusCode) {
    return new ApiError("Не удалось загрузить тайл.", null);
  }

  let body: unknown = cause.response;
  try {
    if (body instanceof Response) body = await body.json();
    if (body instanceof Blob) body = await body.text();
    if (typeof body === "string") body = JSON.parse(body);
  } catch {
    body = undefined;
  }

  const detail = readErrorDetail(body);
  return new ApiError(
    detail?.message ?? `Не удалось загрузить тайл (HTTP ${cause.statusCode}).`,
    cause.statusCode,
    detail?.code,
  );
}

export function showRasterLayer(viewer: Viewer, selection: RasterLayerSelection): RasterLayerControls {
  const { details, signal, reportStatus, updateAvailability, updateDetails, updateSnapshot } = selection;
  const rasterId = details.id;
  let mounted: MountedLayer | undefined;
  let snapshot: { details: ReadyRasterDetails; styles: RasterStylesResponse } | undefined;
  let rectangle = rasterRectangle(details);
  let visible = true;
  let alpha = 1;
  let recoveryUsed = false;
  let handlingError = false;
  let hasMounted = false;
  let flightStarted = false;

  function notifyAvailability(): void {
    if (!signal.aborted) updateAvailability(!!mounted, !!rectangle, !!snapshot && !handlingError);
  }

  function reportTileStatus(): void {
    if (!mounted) return;
    reportStatus(!visible ? "Слой скрыт." : mounted.tileLoaded ? "Получен тайл растра." : "Ожидание тайлов…");
  }

  function flyTo(): void {
    if (signal.aborted || !rectangle) return;
    if (flightStarted) viewer.camera.cancelFlight();
    flightStarted = true;
    const finishFlight = () => { flightStarted = false; };
    viewer.camera.flyTo({ destination: rectangle, complete: finishFlight, cancel: finishFlight });
  }

  function removeLayer(): void {
    const previous = mounted;
    mounted = undefined;
    if (!previous) return;
    previous.unsubscribe();
    viewer.imageryLayers.remove(previous.layer, true);
    notifyAvailability();
  }

  function mountLayer(currentDetails: ReadyRasterDetails, style: RasterStyleSelection): void {
    if (
      !rectangle || currentDetails.min_zoom !== 0 ||
      !Number.isInteger(currentDetails.max_zoom) || currentDetails.max_zoom < 0 || currentDetails.max_zoom > 22
    ) {
      reportStatus("Слой недоступен. API вернул некорректные границы или уровни масштаба.");
      return;
    }

    removeLayer();
    const styleId = style.mode === "preset" ? style.id : style.mode;
    const bands = style.mode === "preset" ? null : style.bands.join(",");
    try {
      const provider = new RasterImageryProvider({
        url: new Resource({
          url: `/api/rasters/${encodeURIComponent(rasterId)}/tiles/{z}/{x}/{y}.png`,
          queryParameters: {
            style: "{rasterStyle}",
            rev: "{rasterRevision}",
            ...(bands && { bands: "{rasterBands}" }),
          },
          // A blob request preserves status and the JSON error body in Cesium.
          headers: { Accept: "image/png" },
        }),
        customTags: {
          rasterStyle: () => styleId,
          rasterRevision: () => currentDetails.revision,
          ...(bands && { rasterBands: () => bands }),
        },
        tilingScheme: new WebMercatorTilingScheme(),
        rectangle,
        tileWidth: 256,
        tileHeight: 256,
        minimumLevel: 0,
        maximumLevel: currentDetails.max_zoom,
        hasAlphaChannel: true,
        enablePickFeatures: false,
      }, () => {
        if (signal.aborted || mounted?.provider !== provider || mounted.tileLoaded) return;
        mounted.tileLoaded = true;
        reportTileStatus();
      });
      const layer = new RasterImageryLayer(provider, { show: visible, alpha });
      const unsubscribe = provider.errorEvent.addEventListener((event: TileProviderError) => {
        event.retry = false;
        if (signal.aborted || mounted?.provider !== provider) return;
        handlingError = true;
        removeLayer();
        void handleTileError(event.error, currentDetails.revision, style);
      });
      mounted = { layer, provider, tileLoaded: false, unsubscribe };
      viewer.imageryLayers.add(layer);

      if (!hasMounted) flyTo();
      hasMounted = true;
      notifyAvailability();
      reportTileStatus();
    } catch {
      removeLayer();
      reportStatus("Не удалось подключить растровый слой.");
    }
  }

  async function handleTileError(cause: unknown, failedRevision: string, style: RasterStyleSelection): Promise<void> {
    try {
      const error = await readTileError(cause);
      if (signal.aborted) return;

      const checkRevision = error.status === null || error.isStaleRevision;
      if (checkRevision) snapshot = undefined;
      if (recoveryUsed) {
        reportStatus(`Слой недоступен после восстановления. ${error.message}`);
        return;
      }
      if (!checkRevision) {
        reportStatus(`Слой недоступен. ${error.message}`);
        return;
      }

      recoveryUsed = true;
      reportStatus("Ошибка загрузки тайла. Проверка ревизии растра…");
      const [updatedDetails, updatedStyles] = await Promise.all([
        apiClient.getRasterDetails(rasterId, signal).then((updated) => {
          if (!signal.aborted && updated?.id === rasterId &&
            (updated.status === "ready" || updated.status === "unsupported")) {
            rectangle = updated.status === "ready" ? rasterRectangle(updated) : undefined;
            updateDetails(updated);
            notifyAvailability();
          }
          return updated;
        }),
        apiClient.getRasterStyles(rasterId, signal),
      ]);
      if (signal.aborted) return;

      if (updatedDetails?.status === "unsupported") {
        reportStatus(`Слой недоступен. ${updatedDetails.error.message}`);
        return;
      }
      if (
        updatedDetails?.status !== "ready" || updatedDetails.id !== rasterId ||
        !stylesMatchDetails(updatedDetails, updatedStyles)
      ) {
        reportStatus("Слой недоступен. Метаданные и стили растра не согласованы.");
        return;
      }
      if (updatedDetails.revision === failedRevision) {
        reportStatus(`Слой недоступен. Ревизия растра не изменилась. ${error.message}`);
        return;
      }
      snapshot = { details: updatedDetails, styles: updatedStyles };
      if (!styleAvailable(style, updatedDetails, updatedStyles)) {
        updateSnapshot(updatedDetails, updatedStyles, null);
        reportStatus(style.mode === "preset"
          ? "Выбранный пресет больше недоступен после обновления ревизии."
          : "Выбранная комбинация каналов больше недоступна после обновления ревизии.");
        return;
      }

      updateSnapshot(updatedDetails, updatedStyles, style);
      mountLayer(updatedDetails, style);
    } catch (refreshError) {
      if (signal.aborted) return;
      const reason = refreshError instanceof ApiError
        ? refreshError.message
        : "Не удалось обновить метаданные и стили растра.";
      reportStatus(`Слой недоступен. ${reason}`);
    } finally {
      handlingError = false;
      notifyAvailability();
    }
  }

  signal.addEventListener("abort", () => {
    removeLayer();
    if (flightStarted) viewer.camera.cancelFlight();
  }, { once: true });

  notifyAvailability();
  return {
    connect(styles) {
      if (signal.aborted || snapshot || handlingError) return;
      snapshot = { details, styles };
      const defaultStyle: RasterStyleSelection | null = details.default_style_id
        ? { mode: "preset", id: details.default_style_id }
        : null;
      if (defaultStyle && styleAvailable(defaultStyle, details, styles)) {
        updateSnapshot(details, styles, defaultStyle);
        mountLayer(details, defaultStyle);
      } else {
        updateSnapshot(details, styles, null);
        if (styles.items.length) reportStatus("Выберите стиль для отображения растра.");
        else if (customDataBands(details, styles).length) reportStatus("Выберите каналы для отображения растра.");
        else reportStatus("Для растра нет доступных способов визуализации.");
      }
      notifyAvailability();
    },
    selectStyle(style) {
      if (signal.aborted || handlingError || !snapshot) return;
      if (!styleAvailable(style, snapshot.details, snapshot.styles)) return;
      mountLayer(snapshot.details, style);
    },
    setVisible(value) {
      if (signal.aborted || !mounted) return;
      visible = value;
      mounted.layer.show = visible;
      viewer.scene.requestRender();
      reportTileStatus();
    },
    setOpacity(value) {
      if (signal.aborted || !mounted) return;
      alpha = value;
      mounted.layer.alpha = alpha;
      viewer.scene.requestRender();
    },
    flyTo,
  };
}
