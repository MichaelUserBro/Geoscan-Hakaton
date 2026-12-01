import {
  ImageryLayer,
  Math as CesiumMath,
  Rectangle,
  RequestErrorEvent,
  RequestState,
  Resource,
  UrlTemplateImageryProvider,
  WebMercatorProjection,
  WebMercatorTilingScheme,
  type Request,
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
  type RasterStyle,
  type RasterStylesResponse,
  type ReadyRasterDetails,
} from "../services/api";

export type RasterStyleSelection =
  | { mode: "preset"; id: string }
  | { mode: "gray"; bands: [number] }
  | { mode: "rgb"; bands: [number, number, number] };

export type AppliedRasterStyle = RasterStyle | Exclude<RasterStyleSelection, { mode: "preset" }>;

export interface AppliedRasterSnapshot {
  style: AppliedRasterStyle;
  details: ReadyRasterDetails;
}

export type RasterLayerStatusKind = "info" | "loading" | "warning" | "error";

export interface RasterDisplaySettings {
  style: RasterStyleSelection | null;
  visible: boolean;
  opacity: number;
}

export interface RasterLayerSelection {
  details: ReadyRasterDetails;
  settings: RasterDisplaySettings;
  signal: AbortSignal;
  reportStatus(kind: RasterLayerStatusKind, message: string): void;
  updateAvailability(layerAvailable: boolean, canFlyTo: boolean, stylesAvailable: boolean): void;
  updateDetails(details: RasterDetails): void;
  updateSnapshot(details: ReadyRasterDetails, styles: RasterStylesResponse, style: RasterStyleSelection | null): void;
  updateAppliedStyle(applied: AppliedRasterSnapshot | null): void;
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
  provider: RasterImageryProvider;
  tileLoaded: boolean;
  busyMessage?: string;
  unsubscribe(): void;
}

class RasterImageryLayer extends ImageryLayer {
  override isBaseLayer(): boolean {
    // Cesium stretches the edges of the bottom layer to fill the globe.
    return false;
  }
}

const BUSY_RETRY_DELAY_MS = 600;

class RasterImageryProvider extends UrlTemplateImageryProvider {
  private readonly pendingRequests = new Set<Request>();
  private busyRetry?: { request: Request; cause: RequestErrorEvent };

  constructor(options: UrlTemplateImageryProvider.ConstructorOptions, private readonly onTileLoaded: () => void) {
    super(options);
  }

  override requestImage(...args: Parameters<UrlTemplateImageryProvider["requestImage"]>) {
    const pending = super.requestImage(...args);
    if (!pending) return undefined;
    const request = args[3];
    if (request) this.pendingRequests.add(request);
    return pending.then((image) => {
      const busyRetry = this.busyRetry;
      // Cesium can decline the retry when its scheduler has no open slot.
      if (!image && busyRetry && busyRetry.request === request) throw busyRetry.cause;
      if (image) this.onTileLoaded();
      return image;
    }).finally(() => {
      if (request) this.pendingRequests.delete(request);
      if (this.busyRetry?.request === request) this.busyRetry = undefined;
    });
  }

  async retryBusy(request: Request, cause: unknown): Promise<boolean> {
    if (this.busyRetry || !(cause instanceof RequestErrorEvent) || cause.statusCode !== 503) return false;
    const error = await readTileError(cause);
    if (this.busyRetry || !this.pendingRequests.has(request) || !isBusyTileError(error)) return false;

    // Reserve one retry for the provider instead of queueing a burst of failed tiles.
    this.busyRetry = { request, cause };
    await new Promise<void>((resolve) => window.setTimeout(resolve, BUSY_RETRY_DELAY_MS));
    return this.pendingRequests.has(request) && request.state !== RequestState.CANCELLED &&
      !("cancelled" in request && request.cancelled);
  }

  cancelPendingRequests(): void {
    for (const request of this.pendingRequests) {
      // Cesium's scheduler consumes this cancellation on its next update.
      if ("cancel" in request && typeof request.cancel === "function") request.cancel();
    }
    this.pendingRequests.clear();
  }
}

export function customDataBands(details: ReadyRasterDetails, styles: RasterStylesResponse): RasterBand[] {
  if (!styles.allow_custom_bands || !Array.isArray(details.bands)) return [];
  return details.bands.filter((band) => {
    if (!band || !Number.isInteger(band.index) || band.index < 1) return false;
    if (band.color_interp !== "alpha") return true;

    // B-05 can report a header alpha label for a regular data band.
    const { stretch } = band;
    if (!Array.isArray(stretch) || stretch.length !== 2) return false;
    const [min, max] = stretch;
    return Number.isFinite(min) && Number.isFinite(max) && min < max;
  });
}

function resolveAppliedStyle(
  style: RasterStyleSelection,
  details: ReadyRasterDetails,
  styles: RasterStylesResponse,
): AppliedRasterStyle | undefined {
  if (style.mode === "preset") return styles.items.find((preset) => preset?.id === style.id);

  const bands = customDataBands(details, styles);
  if (style.bands.length === (style.mode === "gray" ? 1 : 3) &&
    style.bands.every((index) => bands.some((band) => band.index === index))) return style;
  return undefined;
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
    if (body instanceof Response) body = await body.clone().json();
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

function isBusyTileError(error: ApiError): boolean {
  return error.status === 503 && error.code === "BUSY";
}

export function showRasterLayer(viewer: Viewer, selection: RasterLayerSelection): RasterLayerControls {
  const { details, settings, signal, reportStatus, updateAvailability, updateDetails, updateSnapshot, updateAppliedStyle } = selection;
  const rasterId = details.id;
  let mounted: MountedLayer | undefined;
  let snapshot: { details: ReadyRasterDetails; styles: RasterStylesResponse } | undefined;
  let rectangle = rasterRectangle(details);
  let recoveryUsed = false;
  let handlingError = false;
  let hasPositionedCamera = false;
  let flightStarted = false;

  function notifyAvailability(): void {
    if (!signal.aborted) updateAvailability(!!mounted, !!rectangle, !!snapshot && !handlingError);
  }

  function reportTileStatus(): void {
    if (!mounted) return;
    if (!settings.visible) reportStatus("info", "Слой скрыт.");
    else if (mounted.busyMessage) reportStatus("warning", `Часть тайлов недоступна. ${mounted.busyMessage}`);
    else if (mounted.tileLoaded) reportStatus("info", "Получен тайл растра.");
    else reportStatus("loading", "Ожидание тайлов…");
  }

  function flyTo(): void {
    if (signal.aborted || !rectangle) return;
    if (flightStarted) viewer.camera.cancelFlight();
    hasPositionedCamera = true;
    flightStarted = true;
    const finishFlight = () => { flightStarted = false; };
    viewer.camera.flyTo({ destination: rectangle, complete: finishFlight, cancel: finishFlight });
  }

  function removeLayer(): void {
    const previous = mounted;
    mounted = undefined;
    if (!previous) return;
    previous.unsubscribe();
    previous.provider.cancelPendingRequests();
    if (!viewer.imageryLayers.remove(previous.layer, true) && !previous.layer.isDestroyed()) {
      previous.layer.destroy();
    }
    updateAppliedStyle(null);
    notifyAvailability();
  }

  function mountLayer(currentDetails: ReadyRasterDetails, applied: AppliedRasterStyle): void {
    if (signal.aborted) return;
    if (
      !rectangle || currentDetails.min_zoom !== 0 ||
      !Number.isInteger(currentDetails.max_zoom) || currentDetails.max_zoom < 0 || currentDetails.max_zoom > 22
    ) {
      reportStatus("error", "Слой недоступен. API вернул некорректные границы или уровни масштаба.");
      return;
    }

    removeLayer();
    const style: RasterStyleSelection = "id" in applied ? { mode: "preset", id: applied.id } : applied;
    const styleId = style.mode === "preset" ? style.id : style.mode;
    const bands = style.mode === "preset" ? null : style.bands.join(",");
    try {
      const provider: RasterImageryProvider = new RasterImageryProvider({
        url: new Resource({
          url: `/api/rasters/${encodeURIComponent(rasterId)}/tiles/{z}/{x}/{y}.png`,
          queryParameters: {
            style: "{rasterStyle}",
            rev: "{rasterRevision}",
            ...(bands && { bands: "{rasterBands}" }),
          },
          // A blob request preserves status and the JSON error body in Cesium.
          headers: { Accept: "image/png" },
          retryAttempts: 1,
          retryCallback: (resource, error) => resource ? provider.retryBusy(resource.request, error) : false,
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
      const layer = new RasterImageryLayer(provider, { show: settings.visible, alpha: settings.opacity });
      const unsubscribe = provider.errorEvent.addEventListener((event: TileProviderError) => {
        event.retry = false;
        void handleTileError(provider, event.error, currentDetails.revision, style);
      });
      mounted = { layer, provider, tileLoaded: false, unsubscribe };
      // Start requesting tiles at the raster extent on the first mount.
      if (!hasPositionedCamera) {
        viewer.camera.setView({ destination: rectangle });
        hasPositionedCamera = true;
      }
      viewer.imageryLayers.add(layer);

      updateAppliedStyle({ style: applied, details: currentDetails });
      notifyAvailability();
      reportTileStatus();
    } catch {
      removeLayer();
      reportStatus("error", "Не удалось подключить растровый слой.");
    }
  }

  async function handleTileError(
    provider: RasterImageryProvider,
    cause: unknown,
    failedRevision: string,
    style: RasterStyleSelection,
  ): Promise<void> {
    if (signal.aborted || mounted?.provider !== provider) return;
    const error = await readTileError(cause);
    if (signal.aborted || mounted?.provider !== provider) return;
    if (isBusyTileError(error)) {
      mounted.busyMessage = error.message;
      reportTileStatus();
      return;
    }

    handlingError = true;
    removeLayer();
    let refresh: AbortController | undefined;
    try {
      const checkRevision = error.status === null || error.isStaleRevision;
      if (checkRevision) snapshot = undefined;
      if (recoveryUsed) {
        reportStatus("error", `Слой недоступен после восстановления. ${error.message}`);
        return;
      }
      if (!checkRevision) {
        reportStatus("error", `Слой недоступен. ${error.message}`);
        return;
      }

      recoveryUsed = true;
      reportStatus("loading", "Ошибка загрузки тайла. Проверка ревизии растра…");
      refresh = new AbortController();
      const refreshSignal = AbortSignal.any([signal, refresh.signal]);
      const [updatedDetails, stylesResult] = await Promise.all([
        apiClient.getRasterDetails(rasterId, refreshSignal).then((updated) => {
          if (refreshSignal.aborted || updated?.id !== rasterId) return updated;
          if (updated.status === "unsupported" || (updated.status === "ready" &&
            typeof updated.revision === "string" && updated.revision.length > 0)) {
            rectangle = updated.status === "ready" ? rasterRectangle(updated) : undefined;
            updateDetails(updated);
            notifyAvailability();
          }
          return updated;
        }),
        // A style error must not cancel the independently useful metadata request.
        apiClient.getRasterStyles(rasterId, refreshSignal).then(
          (styles) => ({ styles }),
          (error: unknown) => {
            if (error instanceof ApiError && error.status === 422 && error.code === "UNSUPPORTED_RASTER") {
              return { styles: null };
            }
            return { error };
          },
        ),
      ]);
      if (signal.aborted) return;

      if (updatedDetails?.id === rasterId && updatedDetails.status === "unsupported") {
        reportStatus("error", `Слой недоступен. ${updatedDetails.error.message}`);
        return;
      }
      if ("error" in stylesResult) throw stylesResult.error;
      const updatedStyles = stylesResult.styles;
      if (
        updatedDetails?.status !== "ready" || updatedDetails.id !== rasterId ||
        !updatedStyles || !stylesMatchDetails(updatedDetails, updatedStyles)
      ) {
        reportStatus("error", "Слой недоступен. Метаданные и стили растра не согласованы.");
        return;
      }
      if (updatedDetails.revision === failedRevision) {
        reportStatus("error", `Слой недоступен. Ревизия растра не изменилась. ${error.message}`);
        return;
      }
      snapshot = { details: updatedDetails, styles: updatedStyles };
      const applied = resolveAppliedStyle(style, updatedDetails, updatedStyles);
      if (!applied) {
        settings.style = null;
        updateSnapshot(updatedDetails, updatedStyles, null);
        reportStatus("error", style.mode === "preset"
          ? "Выбранный пресет больше недоступен после обновления ревизии."
          : "Выбранная комбинация каналов больше недоступна после обновления ревизии.");
        return;
      }

      updateSnapshot(updatedDetails, updatedStyles, style);
      mountLayer(updatedDetails, applied);
    } catch (refreshError) {
      if (signal.aborted) return;
      const reason = refreshError instanceof ApiError
        ? refreshError.message
        : "Не удалось обновить метаданные и стили растра.";
      reportStatus("error", `Слой недоступен. ${reason}`);
    } finally {
      refresh?.abort();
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
      const remembered = settings.style ? resolveAppliedStyle(settings.style, details, styles) : undefined;
      if (!remembered) {
        settings.style = null;
      }
      const applied = remembered ?? (defaultStyle ? resolveAppliedStyle(defaultStyle, details, styles) : undefined);
      updateSnapshot(details, styles, applied ? settings.style ?? defaultStyle : null);
      if (applied) {
        mountLayer(details, applied);
      } else {
        if (styles.items.length) reportStatus("info", "Выберите стиль для отображения растра.");
        else if (customDataBands(details, styles).length) reportStatus("info", "Выберите каналы для отображения растра.");
        else reportStatus("warning", "Для растра нет доступных способов визуализации.");
      }
      notifyAvailability();
    },
    selectStyle(style) {
      if (signal.aborted || handlingError || !snapshot) return;
      const applied = resolveAppliedStyle(style, snapshot.details, snapshot.styles);
      if (!applied) return;
      settings.style = style;
      mountLayer(snapshot.details, applied);
    },
    setVisible(value) {
      if (signal.aborted || !mounted) return;
      settings.visible = value;
      mounted.layer.show = value;
      viewer.scene.requestRender();
      reportTileStatus();
    },
    setOpacity(value) {
      if (signal.aborted || !mounted) return;
      settings.opacity = value;
      mounted.layer.alpha = value;
      viewer.scene.requestRender();
    },
    flyTo,
  };
}
