import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { DANA, setTestRefresh, setTestSession } from "./auth";
import {
  COPILOT_OPEN_KEY,
  type Conversation,
  type ConversationSummary,
  type CopilotStep,
} from "./copilotApi";
import { claim1001, queueClaim } from "./testFixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  setTestSession(DANA);
  setTestRefresh(null);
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

function renderAt(path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

function summary(overrides: Partial<ConversationSummary>): ConversationSummary {
  return {
    conversation_id: "copilot-1",
    title: "First",
    created_at: "2026-06-24T10:00:00Z",
    status: "done",
    ...overrides,
  };
}

function step(overrides: Partial<CopilotStep> = {}): CopilotStep {
  return {
    step_id: "step-1",
    turn_id: "turn-1",
    name: "get_claim",
    category: "claims",
    input: "CLM-1001",
    state: "working",
    result: null,
    started_at: "2026-06-24T10:00:00Z",
    finished_at: null,
    ...overrides,
  };
}

function conversation(overrides: Partial<Conversation> = {}): Conversation {
  return {
    conversation_id: "copilot-1",
    title: "Look up CLM-1001",
    created_at: "2026-06-24T10:00:00Z",
    messages: [
      {
        role: "handler",
        body: "Look up CLM-1001",
        turn_id: "turn-1",
        created_at: "2026-06-24T10:00:00Z",
      },
    ],
    turn: {
      turn_id: "turn-1",
      status: "working",
      turn_started_at: "2026-06-24T10:00:00Z",
      confirmation_answered_at: null,
      finished_at: null,
      answer: null,
      model_calls: null,
      cost: null,
      seconds: null,
      confirmation: null,
    },
    steps: [],
    ...overrides,
  };
}

const ANSWER = `CLM-1001 is a trip delay.

- Meals without receipts

| Claim | Status |
| --- | --- |
| CLM-1002 | waiting |

<img src="x" onerror="window.__copilotHack=1">`;

function copilotBody(
  url: string,
  method: string,
  options: {
    list?: ConversationSummary[];
    current?: Conversation | null;
    created?: Conversation;
    posted?: Conversation;
  },
): unknown {
  if (url.includes("/dispatches")) return "missing";
  if (url.endsWith("/api/conversations") && method === "POST") {
    return options.created ?? conversation();
  }
  if (url.endsWith("/api/conversations")) return options.list ?? [];
  if (url.includes("/confirmation") || url.includes("/messages")) {
    return options.posted ?? conversation();
  }
  if (url.includes("/conversations/")) return options.current ?? conversation();
  if (url.includes("/api/claims/")) return claim1001;
  return [queueClaim];
}

function stubCopilot(options: {
  list?: ConversationSummary[];
  current?: Conversation | null;
  created?: Conversation;
  posted?: Conversation;
}) {
  const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = urlOf(input);
    const method = init?.method ?? "GET";
    const status = url.includes("/dispatches") ? 404 : 200;
    return jsonResponse(copilotBody(url, method, options), status);
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

it("shows the sidebar open, collapsing stores the choice, and a second render reads it back", async () => {
  stubCopilot({});
  renderAt("/");
  expect(await screen.findByLabelText("Copilot")).toBeDefined();
  expect(
    screen.getByRole("button", { name: "Collapse Copilot" }),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Collapse Copilot" }));
  expect(localStorage.getItem(COPILOT_OPEN_KEY)).toBe("false");
  expect(screen.getByRole("button", { name: "Open Copilot" })).toBeDefined();
  cleanup();
  renderAt("/");
  expect(screen.getByRole("button", { name: "Open Copilot" })).toBeDefined();
});

it("greets Dana, then shows a tool card, markdown with a claim link, and no raw HTML", async () => {
  const done = conversation({
    messages: [
      {
        role: "handler",
        body: "Look up CLM-1001",
        turn_id: "turn-1",
        created_at: "2026-06-24T10:00:00Z",
      },
      {
        role: "copilot",
        body: ANSWER,
        turn_id: "turn-1",
        created_at: "2026-06-24T10:00:01Z",
      },
    ],
    turn: {
      turn_id: "turn-1",
      status: "done",
      turn_started_at: "2026-06-24T10:00:00Z",
      confirmation_answered_at: null,
      finished_at: "2026-06-24T10:00:08Z",
      answer: ANSWER,
      model_calls: 2,
      cost: 0.04,
      seconds: 8,
      confirmation: null,
    },
    steps: [
      step({
        state: "done",
        finished_at: "2026-06-24T10:00:03Z",
        result: {
          claim_id: "CLM-1001",
          file: "policy_wording.md",
          owner: "data-governance",
        },
      }),
    ],
  });
  stubCopilot({
    list: [summary({ title: "Look up CLM-1001" })],
    current: done,
  });
  renderAt("/");
  expect(await screen.findByText("Hello, Dana")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Look up CLM-1001" }));
  expect(await screen.findByText("get_claim CLM-1001")).toBeDefined();
  expect(screen.getByText(/Done,/)).toBeDefined();
  fireEvent.click(screen.getByText("get_claim CLM-1001"));
  expect(screen.getByText(/File: policy_wording.md/)).toBeDefined();
  expect(screen.getByText(/Owner: data-governance/)).toBeDefined();
  const copilot = screen.getByLabelText("Copilot");
  const claimLink = copilot.querySelector('a[href="/claims/CLM-1001"]');
  expect(claimLink).not.toBeNull();
  expect(copilot.querySelector('a[href="/claims/CLM-1002"]')).not.toBeNull();
  expect(screen.getByText("Meals without receipts")).toBeDefined();
  expect(copilot.textContent).toContain("waiting");
  expect(copilot.querySelector("img")).toBeNull();
  expect(
    (window as Window & { __copilotHack?: number }).__copilotHack,
  ).toBeUndefined();
  expect(screen.getByLabelText("Ask the Copilot")).toHaveProperty(
    "disabled",
    false,
  );
});

it("disables the box while a turn is working", async () => {
  stubCopilot({
    list: [summary({ title: "Look up CLM-1001" })],
    current: conversation({ steps: [step()] }),
  });
  renderAt("/");
  fireEvent.click(
    await screen.findByRole("button", { name: "Look up CLM-1001" }),
  );
  expect(await screen.findByText("get_claim CLM-1001")).toBeDefined();
  expect(screen.getByText(/Working,/)).toBeDefined();
  expect(screen.getByLabelText("Ask the Copilot")).toHaveProperty(
    "disabled",
    true,
  );
});

it("shows a confirmation card with the amount and disables the message box", async () => {
  const waiting = conversation({
    title: "Sign off?",
    turn: {
      turn_id: "turn-1",
      status: "waiting_for_confirmation",
      turn_started_at: "2026-06-24T10:00:00Z",
      confirmation_answered_at: null,
      finished_at: null,
      answer: null,
      model_calls: 1,
      cost: 0.01,
      seconds: 3,
      confirmation: {
        claim_id: "CLM-1002",
        customer_name: "James Okonkwo",
        amount: 1150,
        reason: "Over the approval limit",
      },
    },
  });
  stubCopilot({
    list: [summary({ title: "Sign off?" })],
    current: waiting,
  });
  renderAt("/");
  fireEvent.click(await screen.findByRole("button", { name: "Sign off?" }));
  expect(await screen.findByText("$1,150.00")).toBeDefined();
  expect(screen.getByText("James Okonkwo")).toBeDefined();
  expect(
    screen.getByRole("button", { name: "Sign off and pay" }),
  ).toBeDefined();
  expect(screen.getByRole("button", { name: "Cancel" })).toBeDefined();
  expect(screen.getByLabelText("Ask the Copilot")).toHaveProperty(
    "disabled",
    true,
  );
  expect(
    screen.getByPlaceholderText("Answer the confirmation first"),
  ).toBeDefined();
});

it("starts a new conversation, lists newest first, shows a failed turn, and keeps message order", async () => {
  const older = summary({
    conversation_id: "copilot-old",
    title: "Older question",
  });
  const newer = summary({
    conversation_id: "copilot-new",
    title: "Newer question",
  });
  const failed = conversation({
    conversation_id: "copilot-new",
    title: "Newer question",
    messages: [
      {
        role: "handler",
        body: "First question",
        turn_id: "turn-1",
        created_at: "2026-06-24T10:00:00Z",
      },
      {
        role: "copilot",
        body: "I could not finish that.",
        turn_id: "turn-1",
        created_at: "2026-06-24T10:00:02Z",
      },
    ],
    turn: {
      turn_id: "turn-1",
      status: "failed",
      turn_started_at: "2026-06-24T10:00:00Z",
      confirmation_answered_at: null,
      finished_at: "2026-06-24T10:00:02Z",
      answer: "I could not finish that.",
      model_calls: 0,
      cost: 0,
      seconds: 1,
      confirmation: null,
    },
  });
  const followOn = conversation({
    conversation_id: "copilot-new",
    messages: [
      ...failed.messages,
      {
        role: "handler",
        body: "Try again",
        turn_id: "turn-2",
        created_at: "2026-06-24T10:01:00Z",
      },
      {
        role: "copilot",
        body: "Here is the second answer.",
        turn_id: "turn-2",
        created_at: "2026-06-24T10:01:02Z",
      },
    ],
    turn: {
      turn_id: "turn-2",
      status: "done",
      turn_started_at: "2026-06-24T10:01:00Z",
      confirmation_answered_at: null,
      finished_at: "2026-06-24T10:01:02Z",
      answer: "Here is the second answer.",
      model_calls: 1,
      cost: 0.01,
      seconds: 2,
      confirmation: null,
    },
  });
  stubCopilot({
    list: [newer, older],
    current: failed,
    posted: followOn,
  });
  renderAt("/");
  expect(
    await screen.findByRole("button", { name: "Newer question" }),
  ).toBeDefined();
  const text = document.body.textContent;
  expect(text.indexOf("Newer question")).toBeLessThan(
    text.indexOf("Older question"),
  );
  fireEvent.click(screen.getByRole("button", { name: "Newer question" }));
  expect(await screen.findByText("I could not finish that.")).toBeDefined();
  expect(screen.getByLabelText("Ask the Copilot")).toHaveProperty(
    "disabled",
    false,
  );
  fireEvent.change(screen.getByLabelText("Ask the Copilot"), {
    target: { value: "Try again" },
  });
  fireEvent.keyDown(screen.getByLabelText("Ask the Copilot"), {
    key: "Enter",
    shiftKey: false,
  });
  expect(await screen.findByText("Here is the second answer.")).toBeDefined();
  const thread = document.body.textContent;
  expect(thread.indexOf("First question")).toBeLessThan(
    thread.indexOf("I could not finish that."),
  );
  expect(thread.indexOf("I could not finish that.")).toBeLessThan(
    thread.indexOf("Try again"),
  );
  expect(thread.indexOf("Try again")).toBeLessThan(
    thread.indexOf("Here is the second answer."),
  );
  fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
  expect(await screen.findByText("Hello, Dana")).toBeDefined();
  expect(screen.queryByText("Here is the second answer.")).toBeNull();
});

it("does not refresh a session with more than 20 minutes left", async () => {
  const refresh = vi.fn(() => Promise.resolve(true));
  setTestRefresh(refresh);
  setTestSession({
    ...DANA,
    expires_at: Date.now() / 1000 + 30 * 60,
  });
  const fetch = stubCopilot({
    created: conversation({ title: "Work the queue" }),
  });
  renderAt("/");
  fireEvent.click(
    await screen.findByRole("button", {
      name: "Work the queue with 10 agents and tell me what needs me",
    }),
  );
  await waitFor(() => {
    expect(
      fetch.mock.calls.some((call) =>
        urlOf(call[0]).endsWith("/api/conversations"),
      ),
    ).toBe(true);
  });
  expect(refresh).not.toHaveBeenCalled();
});

it("refreshes when fewer than 20 minutes remain, and does not post if refresh fails", async () => {
  const refresh = vi.fn(() => Promise.resolve(true));
  setTestRefresh(refresh);
  setTestSession({
    ...DANA,
    expires_at: Date.now() / 1000 + 10 * 60,
  });
  const fetch = stubCopilot({ created: conversation() });
  renderAt("/");
  fireEvent.click(
    await screen.findByRole("button", {
      name: "Work the queue with 10 agents and tell me what needs me",
    }),
  );
  await waitFor(() => {
    expect(refresh).toHaveBeenCalled();
  });
  await waitFor(() => {
    expect(
      fetch.mock.calls.some(
        (call) =>
          urlOf(call[0]).endsWith("/api/conversations") &&
          call[1]?.method === "POST",
      ),
    ).toBe(true);
  });
  cleanup();
  vi.unstubAllGlobals();
  const blocked = vi.fn(() => Promise.resolve(false));
  setTestRefresh(blocked);
  setTestSession({
    ...DANA,
    expires_at: Date.now() / 1000 + 60,
  });
  const fetchAgain = stubCopilot({});
  renderAt("/");
  fireEvent.click(
    await screen.findByRole("button", {
      name: "Work the queue with 10 agents and tell me what needs me",
    }),
  );
  expect(await screen.findByText("Please sign in again.")).toBeDefined();
  expect(
    fetchAgain.mock.calls.some(
      (call) =>
        urlOf(call[0]).endsWith("/api/conversations") &&
        call[1]?.method === "POST",
    ),
  ).toBe(false);
});

it("keeps the queue usable with the sidebar open", async () => {
  stubCopilot({});
  renderAt("/");
  expect(await screen.findByRole("heading", { name: "Queue" })).toBeDefined();
  expect(screen.getByLabelText("Copilot")).toBeDefined();
  expect(screen.getByText("Maya Patel")).toBeDefined();
});
