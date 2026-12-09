import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const event = process.env.npm_lifecycle_event;
const rootEnv = event === "dev:dashboard" || event === "build";

export default defineConfig({
  envDir: rootEnv ? ".." : ".",
  plugins: [react()],
  server: {
    proxy: { "/api": process.env.UNDERCOVER_API ?? "http://127.0.0.1:8000" },
  },
  build: { chunkSizeWarningLimit: 600 },
  test: {
    environment: "jsdom",
    coverage: {
      include: ["src/**"],
      exclude: ["src/main.tsx"],
      thresholds: { statements: 80 },
    },
  },
});
