import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { claimInstructions } from "./testFixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows the instructions with no text field", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          claim: claimInstructions,
        }),
        {
          headers: { "Content-Type": "application/json" },
        },
      ),
    ),
  );
  render(
    <MemoryRouter initialEntries={["/instructions"]}>
      <App />
    </MemoryRouter>,
  );
  expect(
    screen.queryByRole("heading", { name: "Running the queue" }),
  ).toBeNull();
  expect(
    await screen.findByRole("heading", { name: "Working a claim" }),
  ).toBeDefined();
  expect(
    screen.getByText(/Read a section before you rely on it/),
  ).toBeDefined();
  expect(screen.queryByRole("textbox")).toBeNull();
});
