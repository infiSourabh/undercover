import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { EvaluationClaim, EvaluationRun } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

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

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

function evaluation(overrides: Partial<EvaluationRun> = {}): EvaluationRun {
  return {
    run_id: "run-new",
    n: 5,
    set_name: "queue",
    scope: "tiny",
    model: "openai/gpt-6-luna",
    reasoning: "low",
    status: "finished",
    decision_accuracy: 0.4,
    accuracy: 0.4,
    cost_of_mistakes: 1630.5,
    straight_through: 0.6,
    model_cost_per_claim: 0.3,
    seconds_per_claim: 8,
    wall_clock_seconds: 12,
    grade: 2,
    judge_cost: 0.01,
    claims: [],
    ...overrides,
  };
}

function claim(overrides: Partial<EvaluationClaim>): EvaluationClaim {
  return {
    claim_id: "EV-1",
    source_claim_id: "CLM-1",
    status: "decided",
    finished: true,
    outcome: "decline",
    payout: 0,
    handler_outcome: "approve",
    handler_payout: 100,
    miss: true,
    letter: "A",
    same_grounds: 0.8,
    same_section: 0.2,
    ...overrides,
  };
}

it("lists evaluations newest first with the measures", async () => {
  const newer = evaluation();
  const older = evaluation({
    run_id: "run-old",
    decision_accuracy: 1,
    accuracy: 1,
    cost_of_mistakes: 50,
    straight_through: 1,
    model_cost_per_claim: 0.05,
    seconds_per_claim: 2,
    wall_clock_seconds: 3,
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(() => jsonResponse([newer, older])),
  );
  renderAt("/scoreboard");
  expect(await screen.findByText(/\$1,630\.50/)).toBeDefined();
  const text = document.body.textContent;
  expect(text.indexOf("$1,630.50")).toBeLessThan(text.indexOf("$50.00"));
  expect(text).toContain("Decision accuracy 40%");
  expect(text).toContain("Accuracy 40%");
  expect(text).toContain("Straight-through 60%");
  expect(text).toContain("Model cost per claim $0.30");
  expect(text).toContain("Time per claim 8 seconds");
  expect(text).toContain("Whole run 12 seconds");
});

it("opens an evaluation and marks a miss beside an exact match", async () => {
  const detail = evaluation({
    claims: [
      claim({ claim_id: "EV-miss" }),
      claim({
        claim_id: "EV-exact",
        outcome: "refer",
        payout: 0,
        handler_outcome: "refer",
        handler_payout: 0,
        miss: false,
      }),
      claim({
        claim_id: "EV-close",
        outcome: "approve",
        payout: 200.5,
        handler_outcome: "approve",
        handler_payout: 200,
        miss: false,
      }),
    ],
  });
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.includes("/evaluations/run-new")) return jsonResponse(detail);
      return jsonResponse([evaluation()]);
    }),
  );
  renderAt("/scoreboard");
  fireEvent.click(await screen.findByRole("link", { name: "Open" }));
  expect(await screen.findByText("approve $100.00")).toBeDefined();
  expect(screen.getByText("decline $0.00")).toBeDefined();
  expect(screen.getByText("Miss")).toBeDefined();
  expect(screen.getByText("Exact")).toBeDefined();
  expect(
    screen.getByRole("link", { name: "EV-miss" }).getAttribute("href"),
  ).toBe("/claims/EV-miss");
});

it("starts a held-out tiny evaluation at 5 and shows the agent is down", async () => {
  const bodies: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST" && typeof init.body === "string") {
        bodies.push(JSON.parse(init.body));
        return jsonResponse({ detail: "The agent isn't running." }, 503);
      }
      return jsonResponse([]);
    }),
  );
  renderAt("/scoreboard");
  const field = await screen.findByLabelText("Claims at once");
  expect(field).toHaveProperty("value", "5");
  fireEvent.change(field, { target: { value: "5" } });
  fireEvent.change(screen.getByLabelText("Set"), {
    target: { value: "held_out" },
  });
  fireEvent.change(screen.getByLabelText("Scope"), {
    target: { value: "tiny" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Start evaluation" }));
  expect(await screen.findByText("The agent isn't running.")).toBeDefined();
  expect(bodies).toEqual([{ n: 5, set_name: "held_out", scope: "tiny" }]);
  expect(screen.getByText("No evaluations yet.")).toBeDefined();
});

it("shows the average grade and the two checks beside the handler", async () => {
  const detail = evaluation({
    grade: 2,
    claims: [claim({ same_grounds: 0.8, same_section: 0.2 })],
  });
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      if (urlOf(input).includes("/evaluations/run-new"))
        return jsonResponse(detail);
      return jsonResponse([evaluation({ grade: 2 })]);
    }),
  );
  renderAt("/scoreboard");
  expect(await screen.findByText(/Grade 2\.00/)).toBeDefined();
  fireEvent.click(screen.getByRole("link", { name: "Open" }));
  expect(
    await screen.findByText(/A · Same grounds yes · Same section no/),
  ).toBeDefined();
  expect(screen.getByText("approve $100.00")).toBeDefined();
});
