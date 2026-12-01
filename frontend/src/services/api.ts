const API_PREFIX = "/api";
const API_VERSION = 1;

export type ApiErrorCode =
  | "RASTER_NOT_FOUND"
  | "UNSUPPORTED_RASTER"
  | "INVALID_TILE"
  | "INVALID_STYLE"
  | "STALE_REVISION"
  | "BUSY"
  | "READ_FAILED"
  | "INTERNAL";

export interface ApiErrorDetail<Code extends ApiErrorCode = ApiErrorCode> {
  code: Code;
  message: string;
}

export interface ApiErrorResponse {
  error: ApiErrorDetail;
}

export interface HealthResponse {
  status: "ok";
  api_version: typeof API_VERSION;
}

export interface BackendMetricsResponse {
  uptime_s: number;
  tile_requests: number;
  tile_success: number;
  tile_errors: number;
  cache_hits: number;
  cache_misses: number;
  cache_bypass: number;
  cache_bytes: number;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  sample_count: number;
}

export type RasterKind =
  | "rgb"
  | "rgba"
  | "scalar"
  | "palette"
  | "multiband"
  | "unknown";

export type RasterSource = "original" | "optimized";
export type BoundsWgs84 = [west: number, south: number, east: number, north: number];
export type Stretch = [min: number, max: number];
export type BlockShape = [rows: number, cols: number];

interface RasterIdentity {
  id: string;
  name: string;
}

export type RasterSummary = RasterIdentity & (
  | {
      status: "ready";
      kind: RasterKind;
      size_bytes: number;
      bounds_wgs84: BoundsWgs84;
      revision: string;
      default_style_id: string | null;
      error: null;
    }
  | {
      status: "unsupported" | "error";
      kind: RasterKind | null;
      size_bytes: number | null;
      bounds_wgs84: BoundsWgs84 | null;
      revision: string | null;
      default_style_id: null;
      error: ApiErrorDetail;
    }
);

export interface RasterListResponse {
  items: RasterSummary[];
}

export interface RasterBand {
  index: number;
  dtype: string | null;
  color_interp: string | null;
  description: string | null;
  nodata: number | null;
  unit: string | null;
  stretch: Stretch | null;
}

interface RasterDetailsBase extends RasterIdentity {
  compression: string | null;
  is_cog: boolean | null;
  warnings: string[];
}

export interface ReadyRasterDetails extends RasterDetailsBase {
  status: "ready";
  kind: RasterKind;
  size_bytes: number;
  width: number;
  height: number;
  band_count: number;
  crs: string;
  bounds_wgs84: BoundsWgs84;
  bands: (RasterBand & { dtype: string })[];
  is_tiled: boolean;
  block_shapes: BlockShape[];
  overviews: number[];
  source: RasterSource;
  revision: string;
  min_zoom: 0;
  max_zoom: number;
  default_style_id: string | null;
  error: null;
}

export interface UnsupportedRasterDetails extends RasterDetailsBase {
  status: "unsupported";
  kind: RasterKind | null;
  size_bytes: number | null;
  width: number | null;
  height: number | null;
  band_count: number | null;
  crs: string | null;
  bounds_wgs84: BoundsWgs84 | null;
  bands: RasterBand[] | null;
  is_tiled: boolean | null;
  block_shapes: BlockShape[] | null;
  overviews: number[] | null;
  source: RasterSource | null;
  revision: string | null;
  min_zoom: null;
  max_zoom: null;
  default_style_id: null;
  error: ApiErrorDetail<"UNSUPPORTED_RASTER">;
}

export type RasterDetails = ReadyRasterDetails | UnsupportedRasterDetails;

export interface RasterStyleLegend {
  min: number;
  max: number;
  unit: string | null;
}

interface RasterStyleBase {
  id: string;
  label: string;
  colormap: "viridis" | "terrain" | "inferno" | null;
  legend: RasterStyleLegend | null;
}

export type RasterStyle = RasterStyleBase & (
  | {
      mode: "rgb";
      bands: [number, number, number];
      stretch: [Stretch, Stretch, Stretch] | null;
    }
  | {
      mode: "gray" | "color" | "palette";
      bands: [number];
      stretch: [Stretch] | null;
    }
);

export interface RasterStylesResponse {
  default_style_id: string | null;
  items: RasterStyle[];
  allow_custom_bands: boolean;
  revision: string;
}

export function stylesMatchDetails(
  details: ReadyRasterDetails,
  styles: RasterStylesResponse,
): boolean {
  return typeof details.revision === "string" && details.revision.length > 0 &&
    (details.default_style_id === null || typeof details.default_style_id === "string") &&
    !!styles && Array.isArray(styles.items) &&
    styles.revision === details.revision && styles.default_style_id === details.default_style_id;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number | null,
    public readonly code: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }

  get isStaleRevision(): boolean {
    return this.status === 409 && this.code === "STALE_REVISION";
  }
}

export class IncompatibleApiVersionError extends Error {
  constructor(version: number) {
    super(`Несовместимая версия API (v${version} вместо v${API_VERSION}).`);
    this.name = "IncompatibleApiVersionError";
  }
}

export function readErrorDetail(body: unknown): { code: string; message: string } | null {
  if (typeof body !== "object" || body === null || !("error" in body)) {
    return null;
  }

  const detail = body.error;
  if (
    typeof detail !== "object" || detail === null ||
    !("code" in detail) || typeof detail.code !== "string" || !detail.code ||
    !("message" in detail) || typeof detail.message !== "string" || !detail.message.trim()
  ) {
    return null;
  }

  return { code: detail.code, message: detail.message };
}

async function requestJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  signal?.throwIfAborted();

  let response: Response;
  try {
    response = await fetch(`${API_PREFIX}${path}`, {
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal,
    });
  } catch {
    signal?.throwIfAborted();
    throw new ApiError("Не удалось связаться с API GeoRaster.", null);
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    signal?.throwIfAborted();
    if (response.ok) {
      throw new ApiError("API GeoRaster вернул некорректный JSON.", response.status);
    }
  }

  signal?.throwIfAborted();
  if (!response.ok) {
    const detail = readErrorDetail(body);
    throw new ApiError(
      detail?.message ?? `Ошибка API GeoRaster (HTTP ${response.status}).`,
      response.status,
      detail?.code,
    );
  }

  return body as T;
}

const metricCounters = [
  "tile_requests", "tile_success", "tile_errors", "cache_hits",
  "cache_misses", "cache_bypass", "cache_bytes", "sample_count",
] as const satisfies readonly (keyof BackendMetricsResponse)[];

function isNonNegativeNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function isBackendMetricsResponse(body: unknown): body is BackendMetricsResponse {
  if (typeof body !== "object" || body === null || Array.isArray(body)) return false;
  const metrics = body as Record<string, unknown>;
  return isNonNegativeNumber(metrics.uptime_s) &&
    metricCounters.every((key) => {
      const value = metrics[key];
      return isNonNegativeNumber(value) && Number.isSafeInteger(value);
    }) &&
    isNonNegativeNumber(metrics.sample_count) && metrics.sample_count <= 1_000 &&
    (metrics.latency_p50_ms === null || isNonNegativeNumber(metrics.latency_p50_ms)) &&
    (metrics.latency_p95_ms === null || isNonNegativeNumber(metrics.latency_p95_ms));
}

export const apiClient = {
  async getHealth(signal?: AbortSignal): Promise<HealthResponse> {
    const body = await requestJson<unknown>("/health", signal);
    if (
      typeof body !== "object" || body === null || !("status" in body) || body.status !== "ok" ||
      !("api_version" in body) || typeof body.api_version !== "number" ||
      !Number.isSafeInteger(body.api_version) || body.api_version < 1
    ) {
      throw new ApiError("API GeoRaster вернул некорректный ответ /health.", null);
    }
    if (body.api_version !== API_VERSION) {
      throw new IncompatibleApiVersionError(body.api_version);
    }
    return { status: body.status, api_version: body.api_version };
  },

  async getMetrics(signal?: AbortSignal): Promise<BackendMetricsResponse> {
    const body = await requestJson<unknown>("/metrics", signal);
    if (!isBackendMetricsResponse(body)) {
      throw new ApiError("API GeoRaster вернул некорректный ответ /metrics.", null);
    }
    return body;
  },

  listRasters(signal?: AbortSignal): Promise<RasterListResponse> {
    return requestJson("/rasters", signal);
  },

  getRasterDetails(id: string, signal?: AbortSignal): Promise<RasterDetails> {
    return requestJson(`/rasters/${encodeURIComponent(id)}`, signal);
  },

  getRasterStyles(id: string, signal?: AbortSignal): Promise<RasterStylesResponse> {
    return requestJson(`/rasters/${encodeURIComponent(id)}/styles`, signal);
  },
};
