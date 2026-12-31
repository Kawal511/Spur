import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const api = process.env.SPUR_API ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5173, strictPort: true, proxy: { "/api": api } },
  build: { assetsInlineLimit: 0 },
  test: { environment: "jsdom", testTimeout: 15_000, setupFiles: "src/test/setup.ts", restoreMocks: true },
});
