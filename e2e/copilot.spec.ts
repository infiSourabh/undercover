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

async function signIn(page: Page, email = "dana.whitfield@undercover.example") {
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

async function holdOverLimit(request: APIRequestContext): Promise<string> {
  const listed = (await (await agentGet(request, "/api/claims")).json()) as {
    claim_id: string;
    status: string;
  }[];
  const waiting = listed.find(
    (row) => row.status === "waiting" && row.claim_id !== "CLM-1001",
  );
  const claimId = waiting?.claim_id ?? "CLM-1004";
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
        amount: 1150 + claim.policy.limits.deductible,
        quantity: 1,
        kind: "expense",
        nights: 0,
        hours: 0,
      },
    ],
    paid_by_others: 0,
  });
  expect(stored.ok()).toBeTruthy();
  const decided = await agentPost(request, `/api/claims/${claimId}/decision`, {
    outcome: "approve",
    payout: 1150,
    explanation: "Approved over the handler limit.",
    policy_section: "5. Baggage and Personal Effects",
    decided_by: "UnderCover Agent, configuration 1",
  });
  expect(decided.ok()).toBeTruthy();
  return claimId;
}

async function askCopilot(page: Page, message: string) {
  const box = page.getByLabel("Ask the Copilot");
  await box.fill(message);
  await box.press("Enter");
}

test.describe.configure({ mode: "serial" });

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("the sidebar is open on the queue", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("complementary", { name: "Copilot" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Collapse Copilot" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "Queue" })).toBeVisible();
  await expect(page.getByRole("link", { name: "CLM-1001" })).toBeVisible();
});

test("a scripted turn shows lookup, action, refusal, confirmation and a formatted answer", async ({
  page,
  request,
}) => {
  const claimId = await holdOverLimit(request);
  await page.goto("/");
  await askCopilot(page, "Sign off on a held payout");
  const copilot = page.getByRole("complementary", { name: "Copilot" });
  await expect(copilot.getByText("get_claim CLM-1001")).toBeVisible();
  await expect(copilot.getByText("start_dispatch 10").first()).toBeVisible();
  await expect(copilot.getByText("Refused")).toBeVisible();
  await expect(
    copilot.getByRole("button", { name: "Sign off and pay" }),
  ).toBeVisible();
  await expect(copilot.getByText("$1,150.00")).toBeVisible();
  await expect(page.getByLabel("Ask the Copilot")).toBeDisabled();
  await copilot.getByRole("button", { name: "Sign off and pay" }).click();
  await expect(
    copilot.getByRole("link", { name: "CLM-1001" }).first(),
  ).toBeVisible();
  await expect(copilot.getByText("Trip delay meals")).toBeVisible();
  await page.goto(`/claims/${claimId}`);
  await expect(page.getByText("Decided")).toBeVisible();
  const calls = (await (
    await request.get("http://127.0.0.1:8007/calls")
  ).json()) as { authorization: boolean; apiKey: boolean }[];
  expect(calls.length).toBeGreaterThan(0);
  expect(calls.every((call) => call.authorization && !call.apiKey)).toBe(true);
});

test("marcus is not shown a confirmation card", async ({ browser }) => {
  const context = await browser.newContext();
  const marcus = await context.newPage();
  await signIn(marcus, "marcus.oyelaran@undercover.example");
  await marcus.goto("/");
  await askCopilot(marcus, "Sign off on a held payout");
  const copilot = marcus.getByRole("complementary", { name: "Copilot" });
  await expect(
    copilot.getByText("You can't sign off a payout over the limit."),
  ).toBeVisible();
  await expect(
    copilot.getByRole("button", { name: "Sign off and pay" }),
  ).toHaveCount(0);
  await context.close();
});
