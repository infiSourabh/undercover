import { useEffect, useState } from "react";
import { useParams } from "react-router";
import { getJson, postJson } from "./api";
import { useSession } from "./useSession";
import {
  claimType,
  dateTime,
  mediumDate,
  outcomeLabel,
  statusLabel,
  usd,
} from "./format";
import type { ActivityLine, Claim, Handler, ReturnedDecision } from "./types";

export function ClaimPage() {
  const { claimId } = useParams();
  const session = useSession();
  const [claim, setClaim] = useState<Claim | null>(null);
  const [activity, setActivity] = useState<ActivityLine[]>([]);
  const [handlers, setHandlers] = useState<Handler[]>([]);

  useEffect(() => {
    if (claimId === undefined) return;
    let ignore = false;
    void getJson<Claim>(`/api/claims/${claimId}`).then((next) => {
      if (!ignore) setClaim(next);
    });
    void getJson<ActivityLine[]>(`/api/claims/${claimId}/activity`).then(
      (next) => {
        if (!ignore) setActivity(next);
      },
    );
    void getJson<Handler[]>("/api/handlers").then((next) => {
      if (!ignore) setHandlers(next);
    });
    return () => {
      ignore = true;
    };
  }, [claimId]);

  useEffect(() => {
    if (claimId === undefined) return;
    const timer = window.setInterval(() => {
      void getJson<Claim>(`/api/claims/${claimId}`).then(setClaim);
      void getJson<ActivityLine[]>(`/api/claims/${claimId}/activity`).then(
        setActivity,
      );
    }, 1000);
    return () => {
      window.clearInterval(timer);
    };
  }, [claimId]);

  if (claimId === undefined || claim === null) {
    return null;
  }

  function reload() {
    if (claimId === undefined) return;
    void getJson<Claim>(`/api/claims/${claimId}`).then(setClaim);
    void getJson<ActivityLine[]>(`/api/claims/${claimId}/activity`).then(
      setActivity,
    );
  }

  return (
    <article>
      <ClaimHeader claim={claim} />
      <div className="claim-top">
        <DecisionPanel claim={claim} />
        <div>
          <AgentPanel claim={claim} activity={activity} />
          <ClaimActions
            claim={claim}
            canSignOff={
              handlers.find((handler) => handler.email === session?.email)
                ?.can_approve_over_limit === true
            }
            onReload={reload}
          />
        </div>
      </div>
      <ClaimStory claim={claim} />
      <PolicyPanel claim={claim} />
    </article>
  );
}

function ClaimHeader({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <section className="panel">
      <p className="kicker">{claimType(claim.claim_type)}</p>
      <h2>
        <span className="claim-id">{claim.claim_id}</span> {claim.customer_name}
      </h2>
      <p className="lede">{claim.summary}</p>
      <p className="pills">
        <span className={`pill ${claim.status}`}>
          {statusLabel(claim.status)}
        </span>
        {claim.decision !== null ? (
          <span className={`pill ${claim.decision.outcome}`}>
            {outcomeLabel(claim.decision.outcome)}
          </span>
        ) : null}
      </p>
      <dl className="facts">
        <div>
          <dt>Submitted</dt>
          <dd>{mediumDate(claim.submitted_on)}</dd>
        </div>
        <div>
          <dt>Incident</dt>
          <dd>{mediumDate(claim.incident_date)}</dd>
        </div>
        <div>
          <dt>Where</dt>
          <dd>{claim.incident_location}</dd>
        </div>
        <div>
          <dt>Claimed</dt>
          <dd className="money">{usd(claim.amount_claimed)}</dd>
        </div>
        <div>
          <dt>Payout</dt>
          <dd className="money">
            {claim.decision === null ? (
              <span className="muted">Not decided</span>
            ) : (
              usd(claim.decision.payout)
            )}
          </dd>
        </div>
        <div>
          <dt>Paid</dt>
          <dd className="money">
            {claim.payment === null ? (
              <span className="muted">Not paid</span>
            ) : (
              usd(claim.payment.amount)
            )}
          </dd>
        </div>
      </dl>
    </section>
  );
}

function DecisionPanel({ claim }: Readonly<{ claim: Claim }>) {
  const decision = claim.decision;
  return (
    <section className="panel">
      <h3>Decision</h3>
      {decision === null ? (
        <p className="muted">
          No decision yet. The agent has not recorded an outcome, a payout, or
          the policy section it relied on.
        </p>
      ) : (
        <DecisionRecord claim={claim} decision={decision} />
      )}
      <ReturnedDecisions claim={claim} />
    </section>
  );
}

function ReturnedDecisions({ claim }: Readonly<{ claim: Claim }>) {
  const returned = claim.returned ?? [];
  if (returned.length === 0) return null;
  return (
    <>
      <h3>Sent back</h3>
      {returned.map((item) => (
        <ReturnedDecisionView
          key={`${item.returned_at}-${item.note}`}
          item={item}
        />
      ))}
    </>
  );
}

function ReturnedDecisionView({ item }: Readonly<{ item: ReturnedDecision }>) {
  return (
    <div>
      <p className="outcome-line">
        <span className={`pill ${item.outcome}`}>
          {outcomeLabel(item.outcome)}
        </span>
        <span className="money">{usd(item.payout)}</span>
      </p>
      <p>{item.explanation}</p>
      <p>
        {item.handler_name} sent this back on {dateTime(item.returned_at)}.
      </p>
      <p>{item.note}</p>
    </div>
  );
}

function DecisionRecord({
  claim,
  decision,
}: Readonly<{ claim: Claim; decision: NonNullable<Claim["decision"]> }>) {
  const steps = decision.calculation?.calculation ?? [];
  const when = decision.decided_at ? dateTime(decision.decided_at) : "";
  return (
    <>
      <p className="outcome-line">
        <span className={`pill ${decision.outcome}`}>
          {outcomeLabel(decision.outcome)}
        </span>
        <span className="money">{usd(decision.payout)}</span>
      </p>
      <h4>Basis</h4>
      <p className="basis">{decision.policy_section}</p>
      <p>{decision.explanation}</p>
      {steps.map((line) => (
        <p key={line.step} className="calculation">
          {line.step} <span className="money">{usd(line.amount)}</span>
        </p>
      ))}
      {decision.decided_by ? (
        <p>
          Decided by {decision.decided_by}
          {when ? ` on ${when}` : ""}.
        </p>
      ) : null}
      {decision.manual_version ? (
        <p>Claims manual {decision.manual_version}.</p>
      ) : null}
      <HoldSentence claim={claim} />
      {claim.sign_off !== null ? (
        <p>
          {claim.sign_off.handler_name} signed off on{" "}
          {dateTime(claim.sign_off.signed_off_at)}.
        </p>
      ) : null}
      {claim.payment !== null ? (
        <p>
          Paid <span className="money">{usd(claim.payment.amount)}</span> on{" "}
          {dateTime(claim.payment.paid_at)}.
        </p>
      ) : null}
    </>
  );
}

function HoldSentence({ claim }: Readonly<{ claim: Claim }>) {
  if (claim.status !== "waiting_for_sign_off") return null;
  return (
    <p>
      {claim.hold_reason === "gateway"
        ? "The Gateway refused the payment."
        : "This payout is over $1,000. Payment waits until a handler signs off."}
    </p>
  );
}

function AgentPanel({
  claim,
  activity,
}: Readonly<{ claim: Claim; activity: ActivityLine[] }>) {
  const working = claim.status === "in_progress";
  return (
    <section className="panel">
      <h3>Agent at work</h3>
      {working ? <p className="live">Working now</p> : null}
      {activity.length === 0 ? (
        <p className="muted">The agent has not started this claim.</p>
      ) : (
        <ol className="activity">
          {activity.map((line, index) => (
            <li
              key={`${String(index)}-${line.message}`}
              className={line.kind === "refusal" ? "refusal" : undefined}
            >
              {line.message}
            </li>
          ))}
        </ol>
      )}
      <ContextUsed activity={activity} />
    </section>
  );
}

function field(detail: ActivityLine["detail"], name: string): string {
  const value = detail?.[name];
  return typeof value === "string" ? value : "";
}

function ContextUsed({ activity }: Readonly<{ activity: ActivityLine[] }>) {
  const groups = new Map<string, ActivityLine[]>();
  for (const line of activity) {
    const file = field(line.detail, "file");
    if (line.kind !== "lookup" || file === "") continue;
    const current = groups.get(file) ?? [];
    current.push(line);
    groups.set(file, current);
  }
  if (groups.size === 0) return null;
  return (
    <>
      <h3>Context used</h3>
      {[...groups.entries()].map(([file, lines]) => {
        const detail = lines[0]?.detail ?? {};
        return (
          <div key={file} className="context-file">
            <h4>{file}</h4>
            <p>
              {field(detail, "system")}. {field(detail, "owner")}. Reviewed{" "}
              {field(detail, "reviewed")}.
            </p>
            <ul>
              {lines.map((line) => (
                <li key={line.message}>{field(line.detail, "subject")}</li>
              ))}
            </ul>
          </div>
        );
      })}
    </>
  );
}

function ClaimActions({
  claim,
  canSignOff,
  onReload,
}: Readonly<{
  claim: Claim;
  canSignOff: boolean;
  onReload: () => void;
}>) {
  const [note, setNote] = useState("");
  const waiting =
    claim.status === "waiting" ||
    claim.status === "in_progress" ||
    claim.status === "left_for_handler";
  const needsSignOff =
    claim.status === "waiting_for_sign_off" && claim.source_claim_id === null;
  const sentBack = claim.status === "sent_back";

  async function work() {
    await postJson(`/api/claims/${claim.claim_id}/run`, {
      thread_id: crypto.randomUUID(),
    });
    onReload();
  }

  async function signOff() {
    await postJson(`/api/claims/${claim.claim_id}/sign-off`, {});
    onReload();
  }

  async function sendBack() {
    await postJson(`/api/claims/${claim.claim_id}/send-back`, { note });
    onReload();
  }

  if (!waiting && !needsSignOff && !sentBack) {
    return null;
  }

  return (
    <section className="panel actions">
      <h3>Actions</h3>
      {waiting ? (
        <button type="button" onClick={() => void work()}>
          Work this claim
        </button>
      ) : null}
      {needsSignOff && canSignOff ? (
        <>
          <button
            type="button"
            className="secondary"
            onClick={() => void signOff()}
          >
            Sign off
          </button>
          <label>
            Note
            <textarea
              value={note}
              maxLength={1000}
              onChange={(event) => {
                setNote(event.target.value);
              }}
            />
          </label>
          <button
            type="button"
            disabled={note.trim() === ""}
            onClick={() => void sendBack()}
          >
            Send back
          </button>
        </>
      ) : null}
      {needsSignOff && !canSignOff ? (
        <p>You can't sign off a payout over the limit.</p>
      ) : null}
      {sentBack ? <p>This claim is waiting for the next dispatch.</p> : null}
    </section>
  );
}

function ClaimStory({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <section className="panel">
      <h3>Story</h3>
      <p className="story">{claim.story}</p>
      <h3>Items</h3>
      <ul className="items">
        {claim.items.map((item) => (
          <li key={item.description}>
            <span>{item.description}</span>
            <span className="money">{usd(item.amount)}</span>
          </li>
        ))}
      </ul>
      <h3>Documents</h3>
      {claim.documents.map((document) => (
        <p key={document.name} className="document">
          <strong>{document.name}</strong>
          {"\n"}
          {document.content}
        </p>
      ))}
    </section>
  );
}

function PolicyPanel({ claim }: Readonly<{ claim: Claim }>) {
  const limits = claim.policy.limits;
  return (
    <section className="panel">
      <h3>Policy</h3>
      <p>
        {claim.policy.plan_name}. Travelers: {claim.policy.travelers.join(", ")}
        .
      </p>
      <dl className="facts">
        <div>
          <dt>Trip delay max</dt>
          <dd className="money">{usd(limits.trip_delay_max)}</dd>
        </div>
        <div>
          <dt>Baggage max</dt>
          <dd className="money">{usd(limits.baggage_max)}</dd>
        </div>
        <div>
          <dt>Deductible</dt>
          <dd className="money">{usd(limits.deductible)}</dd>
        </div>
      </dl>
      <h3>Earlier claims</h3>
      {claim.previous_claims.length === 0 ? (
        <p className="muted">No earlier claims.</p>
      ) : (
        <ul className="items">
          {claim.previous_claims.map((previous) => (
            <li key={previous.claim_id}>
              <span>
                <span className="claim-id">{previous.claim_id}</span>{" "}
                {previous.summary} ({previous.outcome})
              </span>
              <span className="money">{usd(previous.amount_paid)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
