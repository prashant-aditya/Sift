import { defineConfig } from "vitest/config";
import path from "path";

/**
 * Timing benchmarks (`npm run test:perf`): one file at a time, nothing else
 * running. Same setup as vitest.config.ts, which leaves these files out.
 */
export default defineConfig({
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/__tests__/setup.ts"],
    include: ["src/**/*.perf.test.{ts,tsx}"],
    fileParallelism: false,
    css: false,
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
});
