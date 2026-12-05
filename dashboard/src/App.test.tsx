import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { queueClaim } from "./testFixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  document.documentElement.removeAttribute("data-theme");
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

it("shows the queue with a waiting claim", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => jsonResponse([queueClaim])),
  );
  renderApp("/");
  expect(await screen.findByText("CLM-1001")).toBeDefined();
  expect(screen.getByText("Maya Patel")).toBeDefined();
  expect(screen.getByText("Waiting")).toBeDefined();
  expect(screen.getByText(/Jun 24, 2026/)).toBeDefined();
  expect(screen.getByText("Not decided")).toBeDefined();
});

it("starts in dark mode and toggles to light", () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => jsonResponse([])),
  );
  renderApp("/");
  expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  fireEvent.click(screen.getByRole("button", { name: "Light mode" }));
  expect(document.documentElement.getAttribute("data-theme")).toBe("light");
});
