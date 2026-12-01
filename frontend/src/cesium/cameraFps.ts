import { Matrix4, SceneMode, type Scene } from "cesium";

const WINDOW_MS = 1_000;
const UPDATE_INTERVAL_MS = 350;
const IDLE_LABEL = "— FPS";

export function trackCameraFps(scene: Scene, indicator: HTMLElement): () => void {
  const { camera } = scene;
  let removePostRender: (() => void) | undefined;

  function show(label: string): void {
    if (indicator.textContent !== label) indicator.textContent = label;
  }

  function stop(): void {
    removePostRender?.();
    removePostRender = undefined;
    show(IDLE_LABEL);
  }

  const removeMoveStart = camera.moveStart.addEventListener(() => {
    if (removePostRender) return;
    const frameTimes: number[] = [];
    const lastView = new Matrix4();
    let lastMapWidth: number | undefined;
    let lastUpdate = performance.now();

    removePostRender = scene.postRender.addEventListener(() => {
      const view = camera.viewMatrix;
      const mapWidth = scene.mode === SceneMode.SCENE2D ? camera.positionCartographic.height : undefined;
      // Cesium can render other changes before the delayed moveEnd fires.
      if (Matrix4.equals(view, lastView) && mapWidth === lastMapWidth) return;
      Matrix4.clone(view, lastView);
      lastMapWidth = mapWidth;

      const now = performance.now();
      frameTimes.push(now);
      if (now - lastUpdate < UPDATE_INTERVAL_MS) return;
      lastUpdate = now;

      frameTimes.splice(0, frameTimes.findIndex((time) => time >= now - WINDOW_MS));
      const elapsed = now - frameTimes[0];
      show(frameTimes.length >= 2 && elapsed > 0
        ? `${Math.round((frameTimes.length - 1) * 1_000 / elapsed)} FPS`
        : IDLE_LABEL);
    });
  });
  const removeMoveEnd = camera.moveEnd.addEventListener(stop);

  return () => {
    removeMoveStart();
    removeMoveEnd();
    stop();
  };
}
