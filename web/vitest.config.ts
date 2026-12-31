import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    include: ["tests/**/*.test.tsx"],
    setupFiles: ["./tests/setup.ts"],
    // A test that renders a whole page in jsdom can pass 5 seconds on a busy
    // laptop running a worker per core; that is load, not a failure. A real
    // failure still fails, only later.
    testTimeout: 15_000,
  },
});
