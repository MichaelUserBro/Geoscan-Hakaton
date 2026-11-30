import { defineConfig } from "vite";
import { viteStaticCopy } from "vite-plugin-static-copy";

const cesiumResourceRoot = "node_modules/cesium/Build/Cesium";
const cesiumStaticDirectory = "cesiumStatic";
const cesiumResourceDirectories = ["Workers", "Assets", "ThirdParty", "Widgets"];

const loopbackOptions = {
  host: "127.0.0.1",
  port: 5173,
  strictPort: true,
  proxy: {
    "/api": "http://127.0.0.1:8000",
  },
};

export default defineConfig({
  define: {
    CESIUM_BASE_URL: JSON.stringify(`/${cesiumStaticDirectory}/`),
  },
  plugins: [
    viteStaticCopy({
      targets: cesiumResourceDirectories.map((directory) => ({
        src: `${cesiumResourceRoot}/${directory}`,
        dest: cesiumStaticDirectory,
        rename: { stripBase: cesiumResourceRoot.split("/").length },
      })),
    }),
  ],
  server: loopbackOptions,
  preview: loopbackOptions,
});
