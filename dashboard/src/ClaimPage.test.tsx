import { cleanup, fireEvent, render, screen } from "@testing-library/react";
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
  expect(screen.queryByRole("button", { name: "Send back" })).toBeNull();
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
  expect(screen.queryByRole("button", { name: "Send back" })).toBeNull();
  expect(screen.queryByLabelText("Handler")).toBeNull();
});

it("signs off an over-limit claim as decided and paid", async () => {
  let current: Claim = claim1002;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = urlOf(input);
      const method = init?.method ?? "GET";
      if (method === "POST" && url.includes("sign-off")) {
        current = {
          ...claim1002,
          status: "decided",
          sign_off: {
            handler_id: "HND-01",
            handler_name: "Dana Whitfield",
            signed_off_at: "2026-11-26T14:05:00+00:00",
          },
          payment: {
            amount: 1150,
            paid_at: "2026-11-26T14:05:00+00:00",
            signed_off_by: "HND-01",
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
  expect(await screen.findByText("Decided")).toBeDefined();
  expect(
    await screen.findByText(/Dana Whitfield signed off on Nov 26, 2026/),
  ).toBeDefined();
  expect(screen.queryByText("The agent is paying this claim.")).toBeNull();
  expect(screen.queryByRole("button", { name: "Pay" })).toBeNull();
  expect(
    screen.getByText(
      (_, element) =>
        element?.tagName === "P" &&
        element.textContent.startsWith("Paid $1,150.00 on Nov 26, 2026"),
    ),
  ).toBeDefined();
});

function lookup(file: string, subject: string, owner: string) {
  return {
    message: `Looked up ${subject} in ${file}.`,
    kind: "lookup",
    detail: {
      subject,
      file,
      system: "Context",
      owner,
      reviewed: "2026-03-01",
    },
  };
}

it("sends a decision back and shows the note beside the decision", async () => {
  let current: Claim = claim1002;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = urlOf(input);
      const method = init?.method ?? "GET";
      if (method === "POST" && url.includes("send-back")) {
        current = {
          ...claim1002,
          status: "sent_back",
          decision: null,
          returned: [
            {
              outcome: "approve",
              payout: 1150,
              explanation: "Approved over the handler limit.",
              note: "Check the receipt.",
              handler_name: "Dana Whitfield",
              returned_at: "2026-11-26T14:05:00+00:00",
            },
          ],
        };
        return jsonResponse(current);
      }
      if (url.endsWith("/activity")) {
        return jsonResponse([
          {
            message:
              "Dana Whitfield sent the decision back: Check the receipt.",
          },
        ]);
      }
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse(current);
    }),
  );
  renderClaim("CLM-1002");
  expect(
    await screen.findByRole("button", { name: "Send back" }),
  ).toBeDefined();
  expect(screen.getByRole("button", { name: "Sign off" })).toBeDefined();
  fireEvent.change(screen.getByLabelText("Note"), {
    target: { value: "Check the receipt." },
  });
  fireEvent.click(screen.getByRole("button", { name: "Send back" }));
  expect(
    await screen.findByText("This claim is waiting for the next dispatch."),
  ).toBeDefined();
  expect(screen.getByText("Check the receipt.")).toBeDefined();
  expect(
    screen.getByText(/Dana Whitfield sent this back on Nov 26, 2026/),
  ).toBeDefined();
  expect(
    screen.getByText(
      "Dana Whitfield sent the decision back: Check the receipt.",
    ),
  ).toBeDefined();
});

it("shows a tool call, a lookup, a memory search, a memory save and a refusal", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.endsWith("/activity")) {
        return jsonResponse([
          {
            message: "Called lookup_term.",
            kind: "tool",
            detail: { tool: "lookup_term" },
          },
          lookup("glossary.yaml", "deductible", "Product"),
          {
            message: "Searched memory: delayed flight",
            kind: "memory_search",
            detail: { query: "delayed flight", texts: ["Earlier delay."] },
          },
          {
            message: "Saved this claim and the decision to memory.",
            kind: "memory_save",
            detail: { saved: "Decision: approve" },
          },
          {
            message: "Section 14 needs a reason.",
            kind: "refusal",
            detail: { gateway: false },
          },
        ]);
      }
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse(claim1001);
    }),
  );
  renderClaim("CLM-1001");
  expect(await screen.findByText("Called lookup_term.")).toBeDefined();
  expect(
    screen.getByText("Looked up deductible in glossary.yaml."),
  ).toBeDefined();
  expect(screen.getByText("Searched memory: delayed flight")).toBeDefined();
  expect(
    screen.getByText("Saved this claim and the decision to memory."),
  ).toBeDefined();
  expect(screen.getByText("Section 14 needs a reason.").className).toContain(
    "refusal",
  );
});

it("groups context lookups by file with the source", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.endsWith("/activity")) {
        return jsonResponse([
          lookup("glossary.yaml", "deductible", "Product"),
          lookup("glossary.yaml", "carrier", "Product"),
          lookup("policy_wording.md", "3. Trip Delay", "Legal"),
        ]);
      }
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse(claim1001);
    }),
  );
  renderClaim("CLM-1001");
  expect(
    await screen.findByRole("heading", { name: "Context used" }),
  ).toBeDefined();
  const files = [...document.querySelectorAll(".context-file")];
  expect(files).toHaveLength(2);
  expect(files[0]?.textContent).toContain("glossary.yaml");
  expect(files[0]?.textContent).toContain("Context");
  expect(files[0]?.textContent).toContain("Product");
  expect(files[0]?.textContent).toContain("2026-03-01");
  expect(files[0]?.textContent).toContain("deductible");
  expect(files[0]?.textContent).toContain("carrier");
  expect(files[1]?.textContent).toContain("policy_wording.md");
  expect(files[1]?.textContent).toContain("Legal");
});

it("shows the calculation, the maker, the time and the manual version", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.endsWith("/activity")) return jsonResponse([]);
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse({
        ...claim1001,
        decision: {
          ...claim1001.decision,
          calculation: {
            lines: [{ description: "hotel", amount: 470 }],
            payout: 420,
            calculation: [
              { step: "Claimed", amount: 470 },
              { step: "Deductible", amount: 50 },
            ],
          },
          decided_by: "UnderCover Agent, configuration 1",
          decided_at: "2026-11-26T14:05:00+00:00",
          manual_version: "2026.2",
        },
      });
    }),
  );
  renderClaim("CLM-1001");
  const lines = await screen.findAllByText(/\$470\.00|\$50\.00/);
  expect(lines.length).toBeGreaterThan(0);
  expect(document.querySelectorAll(".calculation")).toHaveLength(2);
  expect(
    screen.getByText(
      /Decided by UnderCover Agent, configuration 1 on Nov 26, 2026/,
    ),
  ).toBeDefined();
  expect(screen.getByText("Claims manual 2026.2.")).toBeDefined();
});

it("says the Gateway refused the payment", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = urlOf(input);
      if (url.endsWith("/activity")) return jsonResponse([]);
      if (url.includes("/handlers")) return jsonResponse(handlers);
      return jsonResponse({ ...claim1002, hold_reason: "gateway" });
    }),
  );
  renderClaim("CLM-1002");
  expect(
    await screen.findByText("The Gateway refused the payment."),
  ).toBeDefined();
  expect(screen.queryByText(/over \$1,000/)).toBeNull();
});
