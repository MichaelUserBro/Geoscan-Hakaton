import "cesium/Build/Cesium/Widgets/widgets.css";
import "./styles/viewer.css";
import { showRasterLayer } from "./cesium/layers";
import { createViewer } from "./cesium/viewer";
import { createRasterCatalog } from "./components/rasterCatalog";

const app = document.getElementById("app");
if (!app) {
  throw new Error("Контейнер GeoRaster не найден.");
}

const workspace = document.createElement("div");
workspace.className = "map-workspace";

const container = document.createElement("div");
container.id = "globe";
container.setAttribute("role", "region");
container.setAttribute("aria-label", "Трёхмерный глобус");
workspace.append(container);
app.append(workspace);

const viewer = createViewer(container);
const catalog = createRasterCatalog((selection) => showRasterLayer(viewer, selection));
workspace.prepend(catalog.element);

function disposeApp(): void {
  window.removeEventListener("pagehide", handlePageHide);
  catalog.dispose();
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
