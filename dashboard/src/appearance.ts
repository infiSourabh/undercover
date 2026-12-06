export type Appearance = "light" | "dark" | "system";

const KEY = "undercover-appearance";
const listeners = new Set<() => void>();

export function readAppearance(): Appearance | null {
  const stored = localStorage.getItem(KEY);
  if (stored === "light" || stored === "dark" || stored === "system") {
    return stored;
  }
  return null;
}

function systemTheme(): "dark" | "light" {
  return window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

export function applyAppearance(choice: Appearance | null): void {
  let theme: "dark" | "light" = "dark";
  if (choice === "light" || choice === "dark") theme = choice;
  else if (choice === "system") theme = systemTheme();
  document.documentElement.setAttribute("data-theme", theme);
}

export function chooseAppearance(choice: Appearance): void {
  localStorage.setItem(KEY, choice);
  applyAppearance(choice);
  listeners.forEach((listener) => {
    listener();
  });
}

export function subscribeAppearance(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
