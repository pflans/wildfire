/// <reference types="vitest/config" />
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// In development the Vite server proxies backend routes to Flask (architecture D1).
// In production Flask serves dist/ itself (spa.py), so the app is always same-origin.
const BACKEND_PATHS = ["/api", "/files", "/report.pdf"];

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const backend = env.VITE_BACKEND_URL || "http://127.0.0.1:5050";
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: Object.fromEntries(BACKEND_PATHS.map((path) => [path, { target: backend }])),
    },
    test: {
      environment: "jsdom",
      globals: true,
      setupFiles: ["./src/test/setup.ts"],
      css: false,
    },
  };
});
