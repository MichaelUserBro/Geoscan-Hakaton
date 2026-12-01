import "cesium/Build/Cesium/Widgets/widgets.css";
import "./styles/viewer.css";
import { trackCameraFps } from "./cesium/cameraFps";
import { showRasterLayer } from "./cesium/layers";
import { createViewer } from "./cesium/viewer";
import { mountBackendMetrics } from "./components/backendMetrics";
import { createRasterCatalog } from "./components/rasterCatalog";
import { apiClient, IncompatibleApiVersionError } from "./services/api";

const app = document.getElementById("app");
const backendStatus = document.getElementById("backend-status");
const cameraFps = document.getElementById("camera-fps");
const metricsPanel = document.getElementById("backend-metrics");
if (!app || !backendStatus || !cameraFps || !(metricsPanel instanceof HTMLDetailsElement)) {
  throw new Error("Не найдены контейнер GeoRaster или элементы шапки.");
}

const workspace = document.createElement("main");
workspace.className = "map-workspace";

const container = document.createElement("div");
container.id = "globe";
container.setAttribute("role", "region");
container.setAttribute("aria-label", "Трёхмерный глобус");
workspace.append(container);
app.append(workspace);

const viewer = createViewer(container);
const disposeCameraFps = trackCameraFps(viewer.scene, cameraFps);
const catalog = createRasterCatalog((selection) => showRasterLayer(viewer, selection));
workspace.prepend(catalog.element);
const disposeBackendMetrics = mountBackendMetrics(metricsPanel);

const healthLifetime = new AbortController();
const healthMessage = document.createElement("span");
healthMessage.className = "backend-status-message";
healthMessage.setAttribute("role", "status");
const healthRetry = document.createElement("button");
healthRetry.type = "button";
healthRetry.textContent = "Проверить";
healthRetry.setAttribute("aria-label", "Проверить подключение к backend");
backendStatus.replaceChildren(healthMessage, healthRetry);

function setBackendStatus(state: "checking" | "available" | "unavailable" | "incompatible", message: string): void {
  healthMessage.dataset.state = state;
  healthMessage.textContent = message;
}

async function checkBackend(): Promise<void> {
  const { signal } = healthLifetime;
  if (signal.aborted || healthMessage.dataset.state === "checking") return;
  setBackendStatus("checking", "Проверка подключения…");
  healthRetry.setAttribute("aria-disabled", "true");
  const timeout = AbortSignal.timeout(5_000);

  try {
    const health = await apiClient.getHealth(AbortSignal.any([signal, timeout]));
    if (!signal.aborted) setBackendStatus("available", `Backend доступен (API v${health.api_version})`);
  } catch (error) {
    if (signal.aborted) return;
    if (error instanceof IncompatibleApiVersionError) {
      setBackendStatus("incompatible", error.message);
    } else {
      setBackendStatus("unavailable", timeout.aborted
        ? "Backend недоступен. Время ожидания истекло."
        : "Backend недоступен.");
    }
  } finally {
    if (!signal.aborted) healthRetry.removeAttribute("aria-disabled");
  }
}

healthRetry.addEventListener("click", () => void checkBackend(), { signal: healthLifetime.signal });
void checkBackend();

function disposeApp(): void {
  window.removeEventListener("pagehide", handlePageHide);
  healthLifetime.abort();
  healthMessage.remove();
  healthRetry.remove();
  catalog.dispose();
  disposeBackendMetrics();
  disposeCameraFps();
  if (!viewer.isDestroyed()) {
    viewer.destroy();
  }
  workspace.remove();
}

function handlePageHide(event: PageTransitionEvent): void {
  if (!event.persisted) {
    disposeApp();
  }
}

window.addEventListener("pagehide", handlePageHide);
import.meta.hot?.dispose(disposeApp);
