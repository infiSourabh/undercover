import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { DANA, MARCUS, setTestSession } from "./auth";
import { App } from "./App";
import { claim1001, claim1002, handlers } from "./testFixtures";
import type { Claim } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setTestSession(DANA);
});

function jsonResponse(data: unknown): Promise<Response> {
  return Promise.resolve(
    new Response(JSON.stringify(data), {
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function urlOf(input: RequestInfo | URL): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.href;
  return input.url;
}

function renderClaim(claimId: string) {
  return render(
    <MemoryRouter initialEntries={[`/claims/${claimId}`]}>
      <App />
    </MemoryRouter>,
  );
}

it("shows the claim story, payout and activity in order", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.endsWith("/activity")) {
        return jsonResponse([
          { message: "Read the claim, the policy, and the claim history" },
          { message: "Read claims manual: 10. Meals without receipts" },
          { message: "Approved $420.00." },
        ]);
      }
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse(claim1001);
    }),
  );
  renderClaim("CLM-1001");
  expect(await screen.findByText(/flight home from Rome/i)).toBeDefined();
  expect(screen.getAllByText("$420.00").length).toBeGreaterThan(0);
  expect(
    screen.getByText(
      "The delay is covered. The payout is the claimed expenses.",
    ),
  ).toBeDefined();
  const lines = [...document.querySelectorAll(".activity li")].map(
    (line) => line.textContent,
  );
  expect(lines[0]).toBe("Read the claim, the policy, and the claim history");
  expect(lines[1]).toBe("Read claims manual: 10. Meals without receipts");
  expect(lines[2]).toBe("Approved $420.00.");
  expect(screen.getByRole("heading", { name: "Agent at work" })).toBeDefined();
  expect(screen.getByText("Jun 24, 2026")).toBeDefined();
  expect(screen.getByText("3. Trip Delay")).toBeDefined();
});

it("shows an empty decision before the agent has worked", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.endsWith("/activity")) return jsonResponse([]);
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse({
        ...claim1001,
        status: "waiting",
        decision: null,
      });
    }),
  );
  renderClaim("CLM-1001");
  expect(await screen.findByText(/No decision yet/)).toBeDefined();
  expect(
    screen.getByText("The agent has not started this claim."),
  ).toBeDefined();
  expect(screen.getAllByText("Not decided").length).toBeGreaterThan(0);
  expect(screen.queryByText("3. Trip Delay")).toBeNull();
});

it("shows no sign-off control on an evaluation copy", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.endsWith("/activity")) return jsonResponse([]);
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse({
        ...claim1002,
        claim_id: "EV-abcdef01",
        source_claim_id: "CLM-1002",
      });
    }),
  );
  renderClaim("EV-abcdef01");
  expect(await screen.findByText(/over \$1,000/)).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it("tells Marcus he cannot sign off a payout over the limit", async () => {
  setTestSession(MARCUS);
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.endsWith("/activity")) return jsonResponse([]);
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse(claim1002);
    }),
  );
  renderClaim("CLM-1002");
  expect(
    await screen.findByText("You can't sign off a payout over the limit."),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
  expect(screen.queryByLabelText("Handler")).toBeNull();
});

it("signs off an over-limit claim, then shows the payment", async () => {
  let current: Claim = claim1002;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = urlOf(input);
      const method = init?.method ?? "GET";
      if (method === "POST" && url.includes("sign-off")) {
        current = {
          ...claim1002,
          status: "in_progress",
          sign_off: {
            handler_id: "HND-01",
            handler_name: "Dana Whitfield",
            signed_off_at: "2026-11-26T14:05:00+00:00",
          },
        };
        return jsonResponse(current);
      }
      if (url.endsWith("/activity")) return jsonResponse([]);
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse(current);
    }),
  );
  renderClaim("CLM-1002");
  expect(await screen.findByRole("button", { name: "Sign off" })).toBeDefined();
  expect(screen.queryByRole("button", { name: "Pay" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Sign off" }));
  expect(
    await screen.findByText(/Dana Whitfield signed off on Nov 26, 2026/),
  ).toBeDefined();
  expect(screen.getByText("The agent is paying this claim.")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Pay" })).toBeNull();
  current = {
    ...current,
    status: "decided",
    payment: {
      amount: 1150,
      paid_at: "2026-11-26T14:05:03+00:00",
      signed_off_by: "HND-01",
      signed_off_at: "2026-11-26T14:05:00+00:00",
    },
  };
  await waitFor(
    () => {
      expect(screen.queryByText("The agent is paying this claim.")).toBeNull();
    },
    { timeout: 3000 },
  );
  expect(
    screen.getByText(
      (_, element) =>
        element?.tagName === "P" &&
        element.textContent.startsWith("Paid $1,150.00 on Nov 26, 2026"),
    ),
  ).toBeDefined();
});
