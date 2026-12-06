import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const dev = process.env.npm_lifecycle_event === "dev:dashboard";

export default defineConfig({
  envDir: dev ? ".." : ".",
  plugins: [react()],
  server: {
    proxy: { "/api": process.env.UNDERCOVER_API ?? "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    coverage: {
      include: ["src/**"],
      exclude: ["src/main.tsx"],
      thresholds: { statements: 80 },
    },
  },
});
