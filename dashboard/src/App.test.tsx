import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { DANA, setTestSession } from "./auth";
import { App } from "./App";
import { queueClaim } from "./testFixtures";
import type { DispatchRun } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
  setTestSession(DANA);
});

function renderApp(path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

function jsonResponse(data: unknown, status = 200): Promise<Response> {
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

function queueFetch(claims: unknown) {
  return vi.fn((input: RequestInfo | URL) => {
    if (urlOf(input).includes("/dispatches"))
      return jsonResponse("missing", 404);
    return jsonResponse(claims);
  });
}

it("lists a sent-back claim as Sent back", async () => {
  vi.stubGlobal(
    "fetch",
    queueFetch([{ ...queueClaim, claim_id: "CLM-1006", status: "sent_back" }]),
  );
  renderApp("/");
  expect(await screen.findByText("CLM-1006")).toBeDefined();
  expect(screen.getAllByText("Sent back").length).toBeGreaterThan(0);
});

it("shows the queue with a waiting claim", async () => {
  vi.stubGlobal("fetch", queueFetch([queueClaim]));
  renderApp("/");
  expect(await screen.findByText("CLM-1001")).toBeDefined();
  expect(screen.getByText("Maya Patel")).toBeDefined();
  expect(screen.getByText("Waiting")).toBeDefined();
  expect(screen.getByText(/Jun 24, 2026/)).toBeDefined();
  expect(screen.getByText("Not decided")).toBeDefined();
});

const finished: DispatchRun = {
  run_id: "run-1",
  n: 3,
  status: "finished",
  model_cost: 0.12,
  working_seconds: 8,
  wall_clock_seconds: 12,
  claims: [
    {
      claim_id: "CLM-1001",
      status: "decided",
      outcome: "approve",
      payout: 420,
    },
    {
      claim_id: "CLM-1002",
      status: "waiting_for_sign_off",
      outcome: "approve",
      payout: 1150,
    },
  ],
  approved: 1,
  declined: 0,
  referred: 0,
  waiting_for_sign_off: [{ claim_id: "CLM-1002", payout: 1150 }],
  left_for_handler: [],
  still_in_progress: [],
};

it("starts a dispatch at 3 and shows the finished summary", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.includes("/dispatches/current")) return jsonResponse(finished);
      if (url.includes("/dispatches"))
        return jsonResponse({ status: "accepted" });
      return jsonResponse([queueClaim]);
    }),
  );
  renderApp("/");
  const field = await screen.findByLabelText("Claims at once");
  expect(field).toHaveProperty("value", "3");
  expect(screen.getAllByText("CLM-1001").length).toBeGreaterThan(0);
  expect(screen.getByText(/Approved 1/)).toBeDefined();
  expect(screen.getByText(/\$1,150\.00/)).toBeDefined();
  expect(screen.getByText(/\$0\.12/)).toBeDefined();
  expect(screen.getByText(/12 seconds/)).toBeDefined();
});

it("shows that the agent isn't running and keeps the queue", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = urlOf(input);
      if (init?.method === "POST") {
        return jsonResponse({ detail: "The agent isn't running." }, 503);
      }
      if (url.includes("/dispatches")) return jsonResponse("missing", 404);
      return jsonResponse([queueClaim]);
    }),
  );
  renderApp("/");
  expect(await screen.findByText("CLM-1001")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Start dispatch" }));
  expect(await screen.findByText("The agent isn't running.")).toBeDefined();
  expect(screen.getByText("CLM-1001")).toBeDefined();
});

it("asks for an email and password and has no sign-up", () => {
  setTestSession(null);
  renderApp("/sign-in");
  expect(screen.getByLabelText("Email")).toBeDefined();
  expect(screen.getByLabelText("Password")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign up" })).toBeNull();
  expect(screen.queryByText(/sign up/i)).toBeNull();
  expect(screen.queryByLabelText("Copilot")).toBeNull();
});

it("shows who is signed in", async () => {
  vi.stubGlobal("fetch", queueFetch([]));
  renderApp("/");
  expect(await screen.findByText("Dana Whitfield")).toBeDefined();
  expect(screen.getByRole("button", { name: "Sign out" })).toBeDefined();
});

it("starts in dark mode and toggles to light", () => {
  vi.stubGlobal("fetch", queueFetch([]));
  renderApp("/");
  expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  fireEvent.click(screen.getByRole("button", { name: "Light mode" }));
  expect(document.documentElement.getAttribute("data-theme")).toBe("light");
});
