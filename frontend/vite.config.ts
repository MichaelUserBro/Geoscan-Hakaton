import { defineConfig } from "vite";

const loopbackOptions = {
  host: "127.0.0.1",
  port: 5173,
  strictPort: true,
  proxy: {
    "/api": "http://127.0.0.1:8000",
  },
};

export default defineConfig({
  server: loopbackOptions,
  preview: loopbackOptions,
});
