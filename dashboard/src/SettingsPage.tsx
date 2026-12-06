import { useEffect, useState } from "react";
import { chooseAppearance, type Appearance } from "./appearance";
import { getJson, putJson } from "./api";
import { useSession } from "./useSession";
import { useAppearance } from "./useAppearance";
import { usd } from "./format";
import type { Handler, Settings } from "./types";

const CANNOT = "You can't sign off a payout over the limit.";

const FIELDS: { key: keyof Settings; label: string }[] = [
  { key: "approval_limit", label: "Approval limit" },
  { key: "accuracy_floor", label: "Accuracy floor" },
  { key: "grade_floor", label: "Grade floor" },
  { key: "noise_accuracy", label: "Noise accuracy" },
  { key: "noise_grade", label: "Noise grade" },
  { key: "noise_cost", label: "Noise cost" },
  { key: "noise_time", label: "Noise time" },
  { key: "tolerance_accuracy", label: "Tolerance accuracy" },
  { key: "tolerance_grade", label: "Tolerance grade" },
  { key: "tolerance_cost", label: "Tolerance cost" },
  { key: "tolerance_time", label: "Tolerance time" },
  { key: "spending_limit", label: "Spending limit" },
  { key: "agents_at_once", label: "Agents at once" },
];

const APPEARANCE: { value: Appearance; label: string }[] = [
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
  { value: "system", label: "Same as the computer" },
];

function payload(settings: Settings): Record<string, number> {
  const body: Record<string, number> = {};
  for (const field of FIELDS) {
    const value = settings[field.key];
    if (typeof value === "number") body[field.key] = value;
  }
  return body;
}

function chosen(choice: Appearance | null, value: Appearance): boolean {
  if (choice === null) return value === "dark";
  return choice === value;
}

export function SettingsPage() {
  const session = useSession();
  const choice = useAppearance();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [senior, setSenior] = useState(false);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    void Promise.all([
      getJson<Settings>("/api/settings"),
      getJson<Handler[]>("/api/handlers"),
    ]).then(([body, handlers]) => {
      setSettings(body);
      const mine = handlers.find((handler) => handler.email === session?.email);
      setSenior(mine?.can_approve_over_limit === true);
    });
  }, [session?.email]);

  if (!settings) return <p>Loading settings.</p>;

  return (
    <section className="panel">
      <header className="page-header">
        <h2>Settings</h2>
        <p>The limits the agent and the improver work under.</p>
      </header>
      {FIELDS.map((field) => (
        <label key={field.key} htmlFor={field.key}>
          {field.label}
          {field.key === "approval_limit"
            ? ` ${usd(settings.approval_limit)}`
            : ""}
          <input
            id={field.key}
            type="number"
            value={Number(settings[field.key])}
            disabled={!senior}
            onChange={(event) => {
              setSettings({
                ...settings,
                [field.key]: Number(event.target.value),
              });
            }}
          />
        </label>
      ))}
      <h3>Models allowed</h3>
      <ul>
        {settings.models.map((model) => (
          <li key={model.model}>
            {model.model} {model.reasoning_efforts.join(", ")} $
            {model.input_per_million} / ${model.output_per_million} per million
          </li>
        ))}
      </ul>
      <fieldset>
        <legend>Appearance</legend>
        {APPEARANCE.map((option) => (
          <label key={option.value}>
            <input
              type="radio"
              name="appearance"
              value={option.value}
              checked={chosen(choice, option.value)}
              onChange={() => {
                chooseAppearance(option.value);
              }}
            />
            {option.label}
          </label>
        ))}
      </fieldset>
      {senior ? (
        <button
          type="button"
          onClick={() => {
            setPending(true);
          }}
        >
          Save settings
        </button>
      ) : (
        <p>{CANNOT}</p>
      )}
      {message ? <p>{message}</p> : null}
      {pending ? (
        <div role="dialog" aria-label="Confirm settings">
          <p>
            Save these settings? The approval limit becomes{" "}
            {usd(settings.approval_limit)}.
          </p>
          <button
            type="button"
            onClick={() => {
              void putJson<Settings>("/api/settings", payload(settings))
                .then((saved) => {
                  setSettings(saved);
                  setPending(false);
                  setMessage("Settings saved.");
                })
                .catch((error: unknown) => {
                  setPending(false);
                  setMessage(
                    error instanceof Error ? error.message : "Try again.",
                  );
                });
            }}
          >
            Confirm
          </button>
          <button
            type="button"
            onClick={() => {
              setPending(false);
            }}
          >
            Cancel
          </button>
        </div>
      ) : null}
    </section>
  );
}
