import { useEffect, useState, type SubmitEvent } from "react";
import { Link } from "react-router";
import { getJson, postJson } from "./api";
import { claimType, mediumDate, statusLabel, usd } from "./format";
import type { ClaimStatus, DispatchRun, QueueClaim } from "./types";

const STATUSES: ClaimStatus[] = [
  "waiting",
  "in_progress",
  "waiting_for_sign_off",
  "sent_back",
  "decided",
  "left_for_handler",
];

export function QueuePage() {
  const [claims, setClaims] = useState<QueueClaim[]>([]);
  const [run, setRun] = useState<DispatchRun | null>(null);
  const [n, setN] = useState(3);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let ignore = false;
    let inflight = false;
    const load = () => {
      if (inflight) return;
      inflight = true;
      void Promise.all([
        getJson<QueueClaim[]>("/api/claims").then((next) => {
          if (!ignore) setClaims(next);
        }),
        getJson<DispatchRun>("/api/dispatches/current")
          .then((next) => {
            if (!ignore) setRun(next);
          })
          .catch(() => {
            if (!ignore) setRun(null);
          }),
      ]).finally(() => {
        inflight = false;
      });
    };
    load();
    const timer = window.setInterval(load, 1000);
    return () => {
      ignore = true;
      window.clearInterval(timer);
    };
  }, []);

  async function start(event: SubmitEvent) {
    event.preventDefault();
    setNotice("");
    try {
      await postJson("/api/dispatches", { n });
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "The agent isn't running.",
      );
    }
  }

  return (
    <section className="panel">
      <div className="panel-head">
        <header className="page-header">
          <h2>Queue</h2>
          <p>Work the claims that are waiting.</p>
        </header>
        <ul className="stats">
          {STATUSES.map((status) => (
            <li key={status} className={`pill ${status}`}>
              {claims.filter((claim) => claim.status === status).length}{" "}
              {statusLabel(status)}
            </li>
          ))}
        </ul>
      </div>
      <form
        className="dispatch"
        onSubmit={(event) => {
          void start(event);
        }}
      >
        <label>
          Claims at once
          <input
            type="number"
            min={1}
            max={25}
            value={n}
            onChange={(event) => {
              setN(Number(event.target.value));
            }}
          />
        </label>
        <button type="submit">Start dispatch</button>
      </form>
      {notice ? <p>{notice}</p> : null}
      <DispatchPanel run={run} />
      <ul className="queue-list">
        {claims.map((claim) => (
          <li key={claim.claim_id} className="queue-row">
            <Link className="claim-id" to={`/claims/${claim.claim_id}`}>
              {claim.claim_id}
            </Link>
            <div className="queue-main">
              <p className="queue-who">
                {claim.customer_name}
                <span className="muted">
                  {mediumDate(claim.submitted_on)} ·{" "}
                  {claimType(claim.claim_type)}
                </span>
              </p>
              <p className="queue-summary">{claim.summary}</p>
            </div>
            <dl className="queue-money">
              <div>
                <dt>Claimed</dt>
                <dd className="money">{usd(claim.amount_claimed)}</dd>
              </div>
              <div>
                <dt>Payout</dt>
                <dd className="money">
                  {claim.payout === null ? (
                    <span className="muted">Not decided</span>
                  ) : (
                    usd(claim.payout)
                  )}
                </dd>
              </div>
            </dl>
            <span className={`pill ${claim.status}`}>
              {statusLabel(claim.status)}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function DispatchPanel({ run }: Readonly<{ run: DispatchRun | null }>) {
  if (run === null) {
    return null;
  }
  return (
    <div>
      <h3>This dispatch</h3>
      <ul className="run-list">
        {run.claims.map((claim) => (
          <li key={claim.claim_id}>
            <span className="claim-id">{claim.claim_id}</span>
            <span className={`pill ${claim.status}`}>
              {statusLabel(claim.status)}
            </span>
          </li>
        ))}
      </ul>
      {run.status === "finished" ? (
        <p>
          Approved {run.approved} · Declined {run.declined} · Referred{" "}
          {run.referred}
          {run.waiting_for_sign_off?.map((claim) => (
            <span key={claim.claim_id}>
              {" "}
              · {claim.claim_id} waiting {usd(claim.payout)}
            </span>
          ))}
        </p>
      ) : null}
      <p>
        Model cost {usd(run.model_cost)} · {run.wall_clock_seconds} seconds
      </p>
    </div>
  );
}
