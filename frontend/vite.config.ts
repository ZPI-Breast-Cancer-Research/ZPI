/// <reference types="vitest/config" />
import { viteCommonjs } from "@originjs/vite-plugin-commonjs";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The app is opened through the gateway (infra/gateway), which serves this dev server and /api
// on one origin, so no dev proxy is configured here.
export default defineConfig({
  // Cornerstone's image codecs are CommonJS + wasm and its decoders run in ES workers
  plugins: [react(), viteCommonjs()],
  optimizeDeps: {
    exclude: ["@cornerstonejs/dicom-image-loader"],
    include: ["dicom-parser"],
  },
  worker: { format: "es" },
  define: { __APP_VERSION__: JSON.stringify(process.env.npm_package_version ?? "dev") },
  server: {
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
    // Host names the dev server answers to besides localhost and IPs (comma-separated), e.g. the
    // public name of a deployment: VITE_ALLOWED_HOSTS=maria.example.com
    allowedHosts: (process.env.VITE_ALLOWED_HOSTS ?? "").split(",").filter(Boolean),
    // File change events don't propagate into docker bind mounts on Windows/macOS.
    watch: { usePolling: process.env.VITE_USE_POLLING === "true" },
  },
  test: {
    environment: "jsdom",
    // Node 25 has its own localStorage, which hides the browser one from jsdom
    poolOptions: { forks: { execArgv: ["--no-experimental-webstorage"] } },
    // npm run test:coverage; reports in coverage/ (html) and in the terminal
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.{ts,tsx}", "src/test/**", "src/main.tsx", "src/vite-env.d.ts", "src/mock.ts"],
      reporter: ["text-summary", "text", "html", "json-summary"],
      // the CI summary step reads json-summary even when a test failed
      reportOnFailure: true,
    },
    projects: [
      // logic on its own, next to the code it checks
      { extends: true, test: { name: "unit", include: ["src/**/*.test.{ts,tsx}"], exclude: ["src/**/*.integration.test.{ts,tsx}"] } },
      // API modules and screens against a simulated backend (MSW)
      { extends: true, test: { name: "integration", include: ["src/**/*.integration.test.{ts,tsx}"], setupFiles: ["src/test/setup.ts"] } },
    ],
  },
});
