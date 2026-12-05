import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";

function venvPython(): string {
  const win = join(process.cwd(), ".venv", "Scripts", "python.exe");
  const unix = join(process.cwd(), ".venv", "bin", "python");
  return existsSync(win) ? win : unix;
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

test.beforeAll(() => {
  execFileSync(venvPython(), ["-m", "backend.seed"], { stdio: "inherit" });
});

test("the queue shows 25 waiting claims", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("a.claim-id")).toHaveCount(25);
  await expect(page.getByRole("link", { name: "CLM-1001" })).toBeVisible();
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
  await request.post("/api/claims/CLM-1001/decision", { data: APPROVE_1001 });
  await page.goto("/claims/CLM-1001");
  await expect(
    page.getByText("The delay is covered. The payout is the claimed expenses."),
  ).toBeVisible();
  await expect(page.getByText("3. Trip Delay")).toBeVisible();
  await expect(page.getByRole("button", { name: "Pay" })).toHaveCount(0);
  await request.post("/api/claims/CLM-1001/payment", { data: { amount: 420 } });
  await expect(page.getByText("Decided")).toBeVisible();
  await expect(page.getByText(/^Paid \$420\.00 on /)).toBeVisible();
});

test("a sign-off on the dashboard reaches the agent's service", async ({
  page,
  request,
}) => {
  await request.post("/api/claims/CLM-1002/decision", { data: APPROVE_1002 });
  await page.goto("/claims/CLM-1002");
  await expect(page.getByRole("button", { name: "Pay" })).toHaveCount(0);
  await page.getByLabel("Handler").selectOption({ label: "Dana Whitfield" });
  await page.getByRole("button", { name: "Sign off" }).click();
  await expect(page.getByText("In progress").first()).toBeVisible();
  await expect(page.getByText(/Dana Whitfield signed off on /)).toBeVisible();
  await expect
    .poll(
      async () => {
        const response = await request.get("http://127.0.0.1:8003/calls");
        return (await response.json()) as { path: string }[];
      },
      { timeout: 5000 },
    )
    .toEqual(
      expect.arrayContaining([
        expect.objectContaining({ path: "/claims/CLM-1002/resume" }),
      ]),
    );

  await request.post("/api/claims/CLM-1002/payment", {
    data: { amount: 1150 },
  });
  await expect(page.getByText("Decided")).toBeVisible();
  await expect(page.getByText(/^Paid \$1,150\.00 on /)).toBeVisible();
  await expect(page.getByText(/Dana Whitfield signed off on /)).toBeVisible();
});

test("a claim shows the section the agent read", async ({ page, request }) => {
  await request.post("/api/claims/CLM-1003/activity", {
    data: { message: "Read policy wording: 3. Trip Delay" },
  });
  await page.goto("/claims/CLM-1003");
  await expect(
    page.getByText("Read policy wording: 3. Trip Delay"),
  ).toBeVisible();
});

test("instructions are read-only", async ({ page }) => {
  await page.goto("/instructions");
  await expect(
    page.getByRole("heading", { name: "Running the queue" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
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
        expect.objectContaining({ path: "/dispatches", body: { n: 3 } }),
      ]),
    );

  const created = await request.post("/api/runs", {
    data: {
      kind: "dispatch",
      n: 3,
      set_name: "",
      scope: "",
      model: "openai/gpt-6-luna",
      reasoning: "low",
    },
  });
  const run = (await created.json()) as { run_id: string };
  await request.post(`/api/runs/${run.run_id}/claims`, {
    data: { claim_ids: ["CLM-1001"] },
  });
  await request.post("/api/claims/CLM-1001/decision", { data: APPROVE_1001 });
  await request.post("/api/claims/CLM-1001/payment", { data: { amount: 420 } });
  await request.post(`/api/runs/${run.run_id}/finish`, {
    data: { status: "finished" },
  });
  await expect(page.getByText(/Approved 1/)).toBeVisible();
  await expect(page.getByText(/Model cost/)).toBeVisible();
});

test("dark mode is the default", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Light mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});
