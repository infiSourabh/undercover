import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";

const AGENT_KEY = "undercover-e2e-key-at-least-32-characters";

function agentPost(request: APIRequestContext, url: string, data?: unknown) {
  return request.post(url, {
    data,
    headers: { "X-API-Key": AGENT_KEY },
  });
}

function agentGet(request: APIRequestContext, url: string) {
  return request.get(url, { headers: { "X-API-Key": AGENT_KEY } });
}

function venvPython(): string {
  const win = join(process.cwd(), ".venv", "Scripts", "python.exe");
  const unix = join(process.cwd(), ".venv", "bin", "python");
  return existsSync(win) ? win : unix;
}

const MAKER = "UnderCover Agent, configuration 1";

async function recordDecision(
  request: APIRequestContext,
  claimId: string,
  body: {
    outcome: string;
    payout: number;
    explanation: string;
    policy_section: string;
  },
) {
  const decided = { ...body, decided_by: MAKER };
  if (body.outcome === "approve") {
    const claim = (await (
      await agentGet(request, `/api/claims/${claimId}`)
    ).json()) as {
      policy_id: string;
      policy: { limits: { deductible: number } };
    };
    const stored = await agentPost(request, "/api/payouts", {
      claim_id: claimId,
      policy_id: claim.policy_id,
      benefit: "emergency_medical",
      lines: [
        {
          description: "Emergency care",
          amount: body.payout + claim.policy.limits.deductible,
          quantity: 1,
          kind: "expense",
          nights: 0,
          hours: 0,
        },
      ],
      paid_by_others: 0,
    });
    expect(stored.ok()).toBeTruthy();
  }
  return agentPost(request, `/api/claims/${claimId}/decision`, decided);
}

const APPROVE_1001 = {
  outcome: "approve",
  payout: 420,
  explanation: "The delay is covered. The payout is the claimed expenses.",
  policy_section: "3. Trip Delay",
};

const APPROVE_1002 = {
  outcome: "approve",
  payout: 1150,
  explanation: "Approved over the handler limit.",
  policy_section: "5. Baggage and Personal Effects",
};

test.describe.configure({ mode: "serial" });

async function signIn(page: Page, email = "dana.whitfield@undercover.example") {
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

test.beforeAll(() => {
  execFileSync(venvPython(), ["-m", "backend.seed"], { stdio: "inherit" });
});

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("the queue shows 26 waiting claims", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("complementary", { name: "Copilot" }),
  ).toBeVisible();
  await expect(page.locator("a.claim-id")).toHaveCount(26);
  await expect(page.getByRole("link", { name: "CLM-1001" })).toBeVisible();
  await expect(page.getByRole("link", { name: "CLM-1901" })).toBeVisible();
  await expect(page.getByText("Waiting").first()).toBeVisible();
});

test("a claim shows the story and no decision section yet", async ({
  page,
}) => {
  await page.goto("/claims/CLM-1001");
  await expect(page.getByText("Maya Patel").first()).toBeVisible();
  await expect(page.getByText(/canceled by Meridian Air/)).toBeVisible();
  await expect(page.getByText("3. Trip Delay")).toHaveCount(0);
});

test("an under-limit approval paid by the agent shows decided", async ({
  page,
  request,
}) => {
  await recordDecision(request, "CLM-1001", APPROVE_1001);
  await page.goto("/claims/CLM-1001");
  await expect(
    page.getByText("The delay is covered. The payout is the claimed expenses."),
  ).toBeVisible();
  await expect(page.getByText("3. Trip Delay")).toBeVisible();
  await expect(page.getByRole("button", { name: "Pay" })).toHaveCount(0);
  await agentPost(request, "/api/claims/CLM-1001/payment", { amount: 420 });
  await expect(page.getByText("Decided")).toBeVisible();
  await expect(page.getByText(/^Paid \$420\.00 on /)).toBeVisible();
});

test("a sign-off pays the claim and asks the agent to resume", async ({
  page,
  request,
}) => {
  await recordDecision(request, "CLM-1002", APPROVE_1002);
  await page.goto("/claims/CLM-1002");
  await expect(page.getByRole("button", { name: "Pay" })).toHaveCount(0);
  await page.getByRole("button", { name: "Sign off", exact: true }).click();
  await expect(page.getByText("Decided")).toBeVisible();
  await expect(page.getByText(/^Paid \$1,150\.00 on /)).toBeVisible();
  await expect(page.getByText(/Dana Whitfield signed off on /)).toBeVisible();
  const response = await request.get("http://127.0.0.1:8003/calls");
  const calls = (await response.json()) as {
    path: string;
    body: { operation?: string };
  }[];
  expect(
    calls.some(
      (call) =>
        call.path === "/invocations" && call.body.operation === "resume_claim",
    ),
  ).toBe(true);
});

test("a claim shows the section the agent read", async ({ page, request }) => {
  await agentPost(request, "/api/claims/CLM-1003/activity", {
    message: "Read policy wording: 3. Trip Delay",
  });
  await page.goto("/claims/CLM-1003");
  await expect(
    page.getByText("Read policy wording: 3. Trip Delay"),
  ).toBeVisible();
});

test("the configuration page shows version 1 and no text field", async ({
  page,
}) => {
  await page.goto("/configuration");
  await expect(page.getByRole("heading", { name: "Version 1" })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
  await expect(page.locator(".shell textarea")).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Version 1" })).toBeVisible();
});

test("dana can change the limit and marcus cannot", async ({
  page,
  browser,
}) => {
  await page.goto("/settings");
  await expect(page.getByText("$1,000.00")).toBeVisible();
  await page.getByLabel("Approval limit").fill("2000");
  await page.getByRole("button", { name: "Save settings" }).click();
  const saved = page.waitForResponse(
    (response) =>
      response.url().includes("/api/settings") &&
      response.request().method() === "PUT",
  );
  await page.getByRole("button", { name: "Confirm" }).click();
  expect((await saved).status()).toBe(200);
  await expect(page.getByText("Settings saved.")).toBeVisible();
  await expect(page.getByLabel("Approval limit")).toHaveValue("2000");

  const context = await browser.newContext();
  const marcus = await context.newPage();
  await signIn(marcus, "marcus.oyelaran@undercover.example");
  await marcus.goto("/settings");
  await expect(
    marcus.getByText("You can't sign off a payout over the limit."),
  ).toBeVisible();
  await expect(
    marcus.getByRole("button", { name: "Save settings" }),
  ).toHaveCount(0);
  await context.close();

  await page.getByLabel("Approval limit").fill("1000");
  await page.getByRole("button", { name: "Save settings" }).click();
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByText("Settings saved.")).toBeVisible();
  await expect(page.getByLabel("Approval limit")).toHaveValue("1000");
});

test("starting a dispatch asks the agent and then shows the summary", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await expect(page.getByLabel("Claims at once")).toHaveValue("3");
  await page.getByRole("button", { name: "Start dispatch" }).click();
  await expect
    .poll(async () => {
      const response = await request.get("http://127.0.0.1:8003/calls");
      return (await response.json()) as { path: string; body: unknown }[];
    })
    .toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          path: "/invocations",
          body: { operation: "start_dispatch", n: 3 },
        }),
      ]),
    );

  const created = await agentPost(request, "/api/runs", {
    kind: "dispatch",
    n: 3,
    set_name: "",
    scope: "",
    model: "openai/gpt-6-luna",
    reasoning: "low",
  });
  const run = (await created.json()) as { run_id: string };
  await agentPost(request, `/api/runs/${run.run_id}/claims`, {
    claim_ids: ["CLM-1001"],
  });
  await recordDecision(request, "CLM-1001", APPROVE_1001);
  await agentPost(request, "/api/claims/CLM-1001/payment", { amount: 420 });
  await agentPost(request, `/api/runs/${run.run_id}/finish`, {
    status: "finished",
  });
  await expect(page.getByText(/Approved 1/)).toBeVisible();
  await expect(page.getByText(/Model cost/)).toBeVisible();
});

test("starting an evaluation asks the agent", async ({ page, request }) => {
  await page.goto("/scoreboard");
  await expect(page.getByLabel("Claims at once")).toHaveValue("5");
  await expect(page.getByLabel("Set")).toHaveValue("held_out");
  await expect(page.getByLabel("Scope")).toHaveValue("tiny");
  await page.getByRole("button", { name: "Start evaluation" }).click();
  await expect
    .poll(async () => {
      const response = await request.get("http://127.0.0.1:8003/calls");
      return (await response.json()) as { path: string; body: unknown }[];
    })
    .toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          path: "/invocations",
          body: {
            operation: "start_evaluation",
            n: 5,
            set_name: "held_out",
            scope: "tiny",
          },
        }),
      ]),
    );
});

test("an evaluation shows on the scoreboard and the queue is unchanged", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await expect(page.getByRole("link", { name: "CLM-1003" })).toBeVisible();
  const before = (await page.locator(".stats .pill").allInnerTexts()).map(
    (text) => text.replaceAll(/\s+/g, " ").trim(),
  );
  const created = await agentPost(request, "/api/runs", {
    kind: "evaluation",
    n: 5,
    set_name: "queue",
    scope: "tiny",
    model: "openai/gpt-6-luna",
    reasoning: "low",
  });
  expect(created.ok()).toBeTruthy();
  const run = (await created.json()) as { run_id: string };
  const scored = (await (
    await agentGet(request, `/api/evaluations/${run.run_id}`)
  ).json()) as {
    claims: { claim_id: string; source_claim_id: string }[];
  };
  const copy = Object.fromEntries(
    scored.claims.map((row) => [row.source_claim_id, row.claim_id]),
  );
  const note = { explanation: "Fixture.", policy_section: "3. Trip Delay" };
  for (const [source, outcome, payout] of [
    ["CLM-1021", "approve", 825.5],
    ["CLM-1020", "decline", 0],
    ["CLM-1015", "approve", 80],
    ["CLM-1017", "refer", 0],
  ] as const) {
    const decision = await recordDecision(request, copy[source], {
      ...note,
      outcome,
      payout,
    });
    expect(decision.ok()).toBeTruthy();
  }
  const finished = await agentPost(request, `/api/runs/${run.run_id}/finish`, {
    status: "finished",
  });
  expect(finished.ok()).toBeTruthy();
  const judged = await request.get("http://127.0.0.1:8005/calls");
  expect(await judged.json()).toBeGreaterThan(0);
  await page.goto("/scoreboard");
  await expect(page.getByText("$1,630.50")).toBeVisible();
  await page.getByRole("link", { name: "Open" }).click();
  await page.getByRole("link", { name: copy["CLM-1015"] }).click();
  await expect(
    page.getByRole("button", { name: "Sign off", exact: true }),
  ).toHaveCount(0);
  await page.goto("/");
  await expect(page.getByRole("link", { name: "CLM-1003" })).toBeVisible();
  const after = (await page.locator(".stats .pill").allInnerTexts()).map(
    (text) => text.replaceAll(/\s+/g, " ").trim(),
  );
  expect(after).toEqual(before);
});

test("signing out returns to the sign-in page", async ({ page }) => {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await page.goto("/");
  await expect(page.getByLabel("Email")).toBeVisible();
  await expect(page.getByRole("link", { name: "CLM-1001" })).toHaveCount(0);
});

test("dark mode is the default", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Light mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.getByRole("button", { name: "Dark mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("dana approves a proposal the api recorded", async ({ page, request }) => {
  const created = await agentPost(request, "/api/rounds/record", {
    thread_id: "e2e-round",
  });
  expect(created.ok()).toBeTruthy();
  const round = (await created.json()) as { round_id: string };
  const recorded = await agentPost(
    request,
    `/api/rounds/${round.round_id}/record`,
    {
      stage: "A change is waiting for approval",
      done: 0,
      of: 0,
      tool: "propose_change",
      instructions: "New instructions",
      model: "openai/gpt-6-luna",
      reasoning_effort: "low",
      recipe: "",
      reason: "It should approve less.",
    },
  );
  expect(recorded.ok()).toBeTruthy();
  await page.goto("/improvement");
  await page.getByRole("button", { name: "Approve" }).click();
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect
    .poll(async () => {
      const response = await request.get("http://127.0.0.1:8003/calls");
      const calls = (await response.json()) as {
        path: string;
        body: { operation?: string; round_id?: string };
      }[];
      return calls;
    })
    .toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          path: "/invocations",
          body: expect.objectContaining({
            operation: "approve_proposal",
            round_id: round.round_id,
          }),
        }),
      ]),
    );
});
