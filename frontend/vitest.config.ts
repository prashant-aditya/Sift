import { configDefaults, defineConfig } from "vitest/config";
import path from "path";

export default defineConfig({
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/__tests__/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    // Timing benchmarks run on their own (`npm run test:perf`, vitest.perf.config.ts):
    // beside 30 other test files they measure CPU contention, not the app.
    exclude: [...configDefaults.exclude, "src/**/*.perf.test.{ts,tsx}"],
    css: false,
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
});
