// Конфігурація Vite для сесій тестування зручності (scripts/usability_session.py).
// Розширює vite.config.js: збірка в dist-usability/, а запити /api/* preview-сервер
// передає на бекенд USABILITY_BACKEND_URL без префікса /api. Браузер звертається
// лише до адреси фронтенду, тож CORS бекенду не задіяний.
import { defineConfig, mergeConfig } from "vite";
import base from "./vite.config.js";

const backend = process.env.USABILITY_BACKEND_URL || "http://127.0.0.1:8010";
const proxy = {
  "/api": {
    target: backend,
    changeOrigin: true,
    rewrite: (path) => path.replace(/^\/api/, ""),
  },
};

export default mergeConfig(
  base,
  defineConfig({
    build: { outDir: "dist-usability", emptyOutDir: true },
    preview: { proxy, strictPort: true },
  })
);
