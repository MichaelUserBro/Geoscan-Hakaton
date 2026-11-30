import "cesium/Build/Cesium/Widgets/widgets.css";
import "./styles/viewer.css";
import { createViewer } from "./cesium/viewer";

const app = document.getElementById("app");
if (!app) {
  throw new Error("Контейнер GeoRaster не найден.");
}

const container = document.createElement("div");
container.id = "globe";
container.setAttribute("role", "region");
container.setAttribute("aria-label", "Трёхмерный глобус");
app.append(container);

const viewer = createViewer(container);

function disposeViewer(): void {
  window.removeEventListener("pagehide", handlePageHide);
  if (!viewer.isDestroyed()) {
    viewer.destroy();
  }
  container.remove();
}

function handlePageHide(event: PageTransitionEvent): void {
  if (!event.persisted) {
    disposeViewer();
  }
}

window.addEventListener("pagehide", handlePageHide);
import.meta.hot?.dispose(disposeViewer);
