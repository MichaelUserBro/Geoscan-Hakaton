import { EllipsoidTerrainProvider, Viewer } from "cesium";

export function createViewer(container: HTMLElement): Viewer {
  return new Viewer(container, {
    baseLayer: false,
    baseLayerPicker: false,
    geocoder: false,
    terrainProvider: new EllipsoidTerrainProvider(),
    animation: false,
    timeline: false,
    requestRenderMode: true,
  });
}
