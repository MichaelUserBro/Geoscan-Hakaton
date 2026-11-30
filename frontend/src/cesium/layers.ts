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
  type RasterStylesResponse,
  type ReadyRasterDetails,
} from "../services/api";

export interface RasterLayerSelection {
  details: ReadyRasterDetails;
  styles: RasterStylesResponse;
  signal: AbortSignal;
  reportStatus(message: string): void;
  updateSnapshot(details: ReadyRasterDetails, styles: RasterStylesResponse): void;
}

interface MountedLayer {
  layer: ImageryLayer;
  provider: UrlTemplateImageryProvider;
  unsubscribe(): void;
}

class RasterImageryLayer extends ImageryLayer {
  override isBaseLayer(): boolean {
    // Cesium stretches the edges of the bottom layer to fill the globe.
    return false;
  }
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

export function showRasterLayer(viewer: Viewer, selection: RasterLayerSelection): void {
  const { details, styles, signal, reportStatus, updateSnapshot } = selection;
  if (signal.aborted) return;

  const styleId = details.default_style_id;
  if (!styleId || !styles.items.some((style) => style?.id === styleId)) {
    reportStatus(styles.items.length === 0 && styles.allow_custom_bands
      ? "Для отображения растра нужно явно выбрать каналы."
      : "Слой недоступен. У растра нет доступного стиля по умолчанию.");
    return;
  }

  const rasterId = details.id;
  let mounted: MountedLayer | undefined;
  let recoveryUsed = false;
  let flightStarted = false;

  function removeLayer(): void {
    const previous = mounted;
    mounted = undefined;
    if (!previous) return;
    previous.unsubscribe();
    viewer.imageryLayers.remove(previous.layer, true);
  }

  function mountLayer(snapshot: ReadyRasterDetails, flyTo: boolean): boolean {
    const rectangle = rasterRectangle(snapshot);
    if (
      !rectangle || snapshot.min_zoom !== 0 ||
      !Number.isInteger(snapshot.max_zoom) || snapshot.max_zoom < 0 || snapshot.max_zoom > 22
    ) {
      reportStatus("Слой недоступен. API вернул некорректные границы или уровни масштаба.");
      return false;
    }

    try {
      const provider = new UrlTemplateImageryProvider({
        url: new Resource({
          url: `/api/rasters/${encodeURIComponent(rasterId)}/tiles/{z}/{x}/{y}.png`,
          queryParameters: { style: "{rasterStyle}", rev: "{rasterRevision}" },
          // A blob request preserves status and the JSON error body in Cesium.
          headers: { Accept: "image/png" },
        }),
        customTags: {
          rasterStyle: () => styleId,
          rasterRevision: () => snapshot.revision,
        },
        tilingScheme: new WebMercatorTilingScheme(),
        rectangle,
        tileWidth: 256,
        tileHeight: 256,
        minimumLevel: 0,
        maximumLevel: snapshot.max_zoom,
        hasAlphaChannel: true,
        enablePickFeatures: false,
      });
      const layer = new RasterImageryLayer(provider);
      const unsubscribe = provider.errorEvent.addEventListener((event: TileProviderError) => {
        event.retry = false;
        if (signal.aborted || mounted?.provider !== provider) return;
        removeLayer();
        void handleTileError(event.error, snapshot.revision);
      });
      mounted = { layer, provider, unsubscribe };
      viewer.imageryLayers.add(layer);

      if (flyTo) {
        flightStarted = true;
        const finishFlight = () => { flightStarted = false; };
        viewer.camera.flyTo({ destination: rectangle, complete: finishFlight, cancel: finishFlight });
      }
      reportStatus("Растровый слой подключён.");
      return true;
    } catch {
      removeLayer();
      reportStatus("Не удалось подключить растровый слой.");
      return false;
    }
  }

  async function handleTileError(cause: unknown, failedRevision: string): Promise<void> {
    const error = await readTileError(cause);
    if (signal.aborted) return;

    if (recoveryUsed) {
      reportStatus(`Слой недоступен после восстановления. ${error.message}`);
      return;
    }
    if (error.status !== null && !error.isStaleRevision) {
      reportStatus(`Слой недоступен. ${error.message}`);
      return;
    }

    recoveryUsed = true;
    reportStatus("Ошибка загрузки тайла. Проверка ревизии растра…");
    try {
      const [updatedDetails, updatedStyles] = await Promise.all([
        apiClient.getRasterDetails(rasterId, signal),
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
      if (!updatedStyles.items.some((style) => style?.id === styleId)) {
        reportStatus("Слой недоступен. Выбранный стиль исчез из обновлённого каталога стилей.");
        return;
      }

      if (mountLayer(updatedDetails, false)) updateSnapshot(updatedDetails, updatedStyles);
    } catch (refreshError) {
      if (signal.aborted) return;
      const reason = refreshError instanceof ApiError
        ? refreshError.message
        : "Не удалось обновить метаданные и стили растра.";
      reportStatus(`Слой недоступен. ${reason}`);
    }
  }

  signal.addEventListener("abort", () => {
    removeLayer();
    if (flightStarted) viewer.camera.cancelFlight();
  }, { once: true });

  mountLayer(details, true);
}
