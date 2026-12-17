import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { DANA, MARCUS, setTestSession } from "./auth";
import { handlers } from "./testFixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  setTestSession(DANA);
});

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

function urlOf(input: RequestInfo | URL): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.href;
  return input.url;
}

function jsonResponse(data: unknown, status = 200): Promise<Response> {
  return Promise.resolve(
    new Response(JSON.stringify(data), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function answer(input: RequestInfo | URL, body: unknown): Promise<Response> {
  const url = urlOf(input);
  if (url.includes("/api/handlers")) return jsonResponse(handlers);
  if (url.includes("/api/conversations")) return jsonResponse([]);
  return jsonResponse(body);
}

const before = {
  accuracy: 0.8,
  grade: 2,
  cost_per_claim: 0.01,
  seconds_per_claim: 10,
};
const after = {
  accuracy: 0.92,
  grade: 2,
  cost_per_claim: 0.012,
  seconds_per_claim: 12,
};

function round(stage: string, extra: Record<string, unknown> = {}) {
  return {
    round_id: "round-1",
    stage,
    verdict: "",
    why: "",
    cost: 0.2,
    before: null,
    after: null,
    proposal: null,
    ...extra,
  };
}

it("shows a round moving through its stages", async () => {
  vi.useFakeTimers();
  const stages = [
    {
      rounds: [round("First evaluations, 1 of 3")],
      chart: [],
    },
    {
      rounds: [
        round("A change is waiting for approval", {
          proposal: {
            tool: "propose_change",
            model: "openai/gpt-6-luna",
            reasoning_effort: "low",
            reason: "Fewer approvals.",
            diff: "--- before\n+++ after\n+ Keep the receipt\n- Drop the receipt\n",
          },
        }),
      ],
      chart: [],
    },
    {
      rounds: [
        round("Finished", {
          verdict: "Kept",
          why: "accuracy improved",
          before,
          after,
        }),
      ],
      chart: [
        { version: 1, accuracy: 0.8, grade: 2 },
        { version: 2, accuracy: 0.92, grade: 2 },
      ],
    },
  ];
  let calls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.includes("/api/handlers")) return jsonResponse(handlers);
      if (url.includes("/api/conversations")) return jsonResponse([]);
      const next = stages[Math.min(calls, stages.length - 1)];
      calls += 1;
      return jsonResponse(next);
    }),
  );
  renderAt("/improvement");
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(
    screen.getAllByText("First evaluations, 1 of 3").length,
  ).toBeGreaterThan(0);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1000);
  });
  expect(
    screen.getAllByText("A change is waiting for approval").length,
  ).toBeGreaterThan(0);
  expect(screen.getByText("+ Keep the receipt").dataset.diff).toBe("added");
  expect(screen.getByText("- Drop the receipt").dataset.diff).toBe("removed");
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1000);
  });
  expect(screen.getByText(/Kept accuracy improved/)).toBeDefined();
  expect(screen.getByText("$0.20").className).toContain("num");
  expect(document.querySelector("[data-version='1']")).not.toBeNull();
  expect(document.querySelector("[data-version='2']")).not.toBeNull();
});

it("tells marcus why he cannot start a round", async () => {
  setTestSession(MARCUS);
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) =>
      answer(input, { rounds: [], chart: [] }),
    ),
  );
  renderAt("/improvement");
  expect(
    await screen.findByText("You can't sign off a payout over the limit."),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Start round" })).toBeNull();
  expect(screen.getByText("No rounds yet. Start a round.")).toBeDefined();
  expect(screen.getByRole("link", { name: "Improvement" }).className).toContain(
    "active",
  );
  expect(screen.getByRole("heading", { name: "Improvement" })).toBeDefined();
});

it("asks dana to confirm before approving", async () => {
  const posted: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = urlOf(input);
      if (init?.method === "POST") posted.push(url);
      return answer(input, {
        rounds: [
          round("A change is waiting for approval", {
            proposal: {
              tool: "propose_change",
              model: "openai/gpt-6-luna",
              reasoning_effort: "low",
              reason: "Fewer approvals.",
              diff: "+ Keep the receipt\n",
            },
          }),
        ],
        chart: [],
      });
    }),
  );
  renderAt("/improvement");
  fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
  expect(screen.getByRole("dialog", { name: "Confirm round" })).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
  expect(posted.some((url) => url.endsWith("/approve"))).toBe(true);
});
