import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { DANA, MARCUS, setTestSession } from "./auth";
import { handlers } from "./testFixtures";
import type { Settings } from "./types";

const settings: Settings = {
  approval_limit: 1000,
  accuracy_floor: 0.6,
  grade_floor: 1,
  noise_accuracy: 0.1,
  noise_grade: 0.15,
  noise_cost: 0.15,
  noise_time: 0.15,
  tolerance_accuracy: 0.1,
  tolerance_grade: 0.15,
  tolerance_cost: 1,
  tolerance_time: 0.25,
  spending_limit: 0.5,
  agents_at_once: 25,
  configuration_version: 1,
  recipe_version: 1,
  models: [
    {
      model: "openai/gpt-6-luna",
      reasoning_efforts: ["none", "low", "medium"],
      input_per_million: 0.1,
      output_per_million: 0.5,
    },
    {
      model: "google/gemini-3.5-flash-lite",
      reasoning_efforts: ["minimal", "low"],
      input_per_million: 0.3,
      output_per_million: 2.5,
    },
    {
      model: "deepseek/deepseek-v4.1-flash",
      reasoning_efforts: ["low"],
      input_per_million: 0.3,
      output_per_million: 1.2,
    },
  ],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
  setTestSession(DANA);
});

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

function json(data: unknown, status = 200): Promise<Response> {
  return Promise.resolve(
    new Response(JSON.stringify(data), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function urlOf(input: RequestInfo | URL): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.href;
  return input.url;
}

it("shows version 1 and the claim instructions", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      json({
        current: 1,
        versions: [
          {
            version: 1,
            instructions: "Read a section before you rely on it.",
            model: "openai/gpt-6-luna",
            reasoning_effort: "low",
            reason: "",
            proposed_by: "",
            approved_by: "",
            created_at: "2026-12-06T00:00:00+00:00",
            diff: "",
            accuracy: null,
            grade: null,
            cost_per_claim: null,
            seconds_per_claim: null,
          },
        ],
      }),
    ),
  );
  renderAt("/configuration");
  expect(
    await screen.findByRole("heading", { name: "Version 1" }),
  ).toBeDefined();
  expect(
    screen.getByText(/Read a section before you rely on it/),
  ).toBeDefined();
  expect(document.querySelector(".shell textarea")).toBeNull();
});

it("shows the limit and the three models, and Dana can save", async () => {
  const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = urlOf(input);
    if (init?.method === "PUT") {
      return json({ ...settings, approval_limit: 2000 });
    }
    if (url.includes("/api/handlers")) return json(handlers);
    return json(settings);
  });
  vi.stubGlobal("fetch", fetch);
  renderAt("/settings");
  expect(await screen.findByText(/\$1,000\.00/)).toBeDefined();
  expect(screen.getByText(/openai\/gpt-6-luna/)).toBeDefined();
  expect(screen.getByText(/google\/gemini-3.5-flash-lite/)).toBeDefined();
  expect(screen.getByText(/deepseek\/deepseek-v4.1-flash/)).toBeDefined();
  fireEvent.change(screen.getByLabelText(/Approval limit/), {
    target: { value: "2000" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
  expect(await screen.findByText("Settings saved.")).toBeDefined();
  expect(screen.getByText(/\$2,000\.00/)).toBeDefined();
});

it("tells Marcus he cannot change settings", async () => {
  setTestSession(MARCUS);
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.includes("/api/handlers")) return json(handlers);
      return json(settings);
    }),
  );
  renderAt("/settings");
  expect(
    await screen.findByText("You can't sign off a payout over the limit."),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Save settings" })).toBeNull();
});

it("keeps a dark choice after a reload", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.includes("/api/handlers")) return json(handlers);
      return json(settings);
    }),
  );
  const first = renderAt("/settings");
  fireEvent.click(await screen.findByRole("radio", { name: "Light" }));
  fireEvent.click(screen.getByRole("radio", { name: "Dark" }));
  expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  expect(localStorage.getItem("undercover-appearance")).toBe("dark");
  first.unmount();
  renderAt("/settings");
  expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
});
