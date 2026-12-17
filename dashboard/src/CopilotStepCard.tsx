import { useState } from "react";
import {
  contextMeta,
  elapsedSeconds,
  stepCaption,
  trimmedResult,
  type CopilotStep,
} from "./copilotApi";

const LABELS: Record<string, string> = {
  claims: "Claims",
  records: "Records",
  context: "Context",
  agent: "Agent",
  memory: "Memory",
  action: "Action",
};

function Glyph({ category }: Readonly<{ category: string }>) {
  let shape = <rect x="3" y="4" width="10" height="8" rx="2" />;
  if (category === "action") {
    shape = <polygon points="6,2 14,8 6,14" />;
  } else if (category === "context") {
    shape = <rect x="3" y="2" width="10" height="12" rx="1" />;
  } else if (category === "memory") {
    shape = <circle cx="8" cy="8" r="5" />;
  }
  return (
    <svg viewBox="0 0 16 16" className="copilot-glyph" aria-hidden>
      {shape}
    </svg>
  );
}

function statusLine(step: CopilotStep): string {
  if (step.state === "working") {
    return `Working, ${String(elapsedSeconds(step.started_at))} seconds`;
  }
  if (step.state === "done") {
    const took = elapsedSeconds(step.started_at, step.finished_at);
    return `Done, ${String(took)} seconds`;
  }
  if (step.state === "refused") return "Refused";
  return "Failed";
}

export function CopilotStepCard({ step }: Readonly<{ step: CopilotStep }>) {
  const [open, setOpen] = useState(false);
  const meta = contextMeta(step.result);
  const action = step.category === "action";
  return (
    <button
      type="button"
      className={action ? "copilot-step is-action" : "copilot-step"}
      onClick={() => {
        setOpen((next) => !next);
      }}
    >
      <span className={`copilot-step-icon copilot-kind-${step.category}`}>
        <Glyph category={step.category} />
      </span>
      <span className="copilot-step-body">
        <span className="copilot-step-kind">
          {LABELS[step.category] ?? step.category}
        </span>
        <span className="copilot-step-name">{stepCaption(step)}</span>
        <span className="copilot-step-state">
          {step.state === "working" ? (
            <span className="copilot-spinner" />
          ) : null}
          {statusLine(step)}
        </span>
        {open ? (
          <span className="copilot-step-detail">
            <span>Request: {step.input || step.name}</span>
            <span>Result: {trimmedResult(step.result)}</span>
            {meta.file ? <span>File: {meta.file}</span> : null}
            {meta.owner ? <span>Owner: {meta.owner}</span> : null}
          </span>
        ) : null}
      </span>
    </button>
  );
}
