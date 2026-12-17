import { defineConfig } from "@playwright/test";

// Playwright uses its own ports, and a stand-in for the agent's service on 8003,
// so it never reaches the servers that `npm run dev` starts.
export default defineConfig({
  testDir: "e2e",
  outputDir: "e2e/test-results",
  reporter: "list",
  fullyParallel: false,
  workers: 1,
  use: { baseURL: "http://localhost:5174" },
  webServer: [
    {
      command: "node e2e/auth_stand_in.ts",
      url: "http://127.0.0.1:8004/health",
      reuseExistingServer: false,
    },
    {
      command: "node e2e/agent_stand_in.ts",
      url: "http://127.0.0.1:8003/ping",
      reuseExistingServer: false,
    },
    {
      command: "node e2e/judge_stand_in.ts",
      url: "http://127.0.0.1:8005/health",
      reuseExistingServer: false,
    },
    {
      command: "node e2e/copilot_stand_in.ts",
      url: "http://127.0.0.1:8007/health",
      env: { UNDERCOVER_API: "http://127.0.0.1:8001" },
      reuseExistingServer: false,
    },
    {
      command:
        "uv run -m backend.seed && uv run -m uvicorn backend.main:app --port 8001",
      url: "http://127.0.0.1:8001/api/health",
      env: {
        UNDERCOVER_AGENT: "http://127.0.0.1:8003",
        UNDERCOVER_AGENT_RUNTIME: "",
        UNDERCOVER_COPILOT: "http://127.0.0.1:8007",
        UNDERCOVER_COPILOT_RUNTIME: "",
        UNDERCOVER_API_KEY: "undercover-e2e-key-at-least-32-characters",
        VITE_SUPABASE_URL: "http://127.0.0.1:8004",
        OPENROUTER_ORIGIN: "http://127.0.0.1:8005",
      },
      reuseExistingServer: false,
    },
    {
      command: "npx vite dashboard --port 5174 --strictPort",
      url: "http://localhost:5174",
      env: {
        UNDERCOVER_API: "http://127.0.0.1:8001",
        VITE_SUPABASE_URL: "http://127.0.0.1:8004",
        VITE_SUPABASE_PUBLISHABLE_KEY: "test-publishable",
      },
      reuseExistingServer: false,
    },
  ],
});
