import { useEffect, useState, type SubmitEvent } from "react";
import { Link, useParams } from "react-router";
import { getJson, postJson } from "./api";
import { percent, seconds, usd } from "./format";
import type { EvaluationClaim, EvaluationRun } from "./types";

export function ScoreboardPage() {
  const { runId } = useParams();
  const [runs, setRuns] = useState<EvaluationRun[]>([]);
  const [run, setRun] = useState<EvaluationRun | null>(null);
  const [n, setN] = useState(5);
  const [setName, setSetName] = useState<"queue" | "held_out">("held_out");
  const [scope, setScope] = useState<"all" | "tiny">("tiny");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let ignore = false;
    const load = () => {
      if (runId) {
        void getJson<EvaluationRun>(`/api/evaluations/${runId}`).then(
          (next) => {
            if (!ignore) setRun(next);
          },
        );
        return;
      }
      void getJson<EvaluationRun[]>("/api/evaluations").then((next) => {
        if (!ignore) setRuns(next);
      });
    };
    load();
    const timer = window.setInterval(load, 1000);
    return () => {
      ignore = true;
      window.clearInterval(timer);
    };
  }, [runId]);

  async function start(event: SubmitEvent) {
    event.preventDefault();
    setNotice("");
    try {
      await postJson("/api/evaluations", {
        n,
        set_name: setName,
        scope,
      });
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "The agent isn't running.",
      );
    }
  }

  if (runId) {
    return (
      <section className="panel">
        <h2>Evaluation</h2>
        <p>
          <Link to="/scoreboard">All evaluations</Link>
        </p>
        {run ? <EvaluationDetail run={run} /> : null}
      </section>
    );
  }

  return (
    <section className="panel">
      <header className="page-header">
        <h2>Scoreboard</h2>
        <p>See how the agent did, including the average grade.</p>
      </header>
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
        <label>
          Set
          <select
            value={setName}
            onChange={(event) => {
              const value = event.target.value;
              if (value === "queue" || value === "held_out") setSetName(value);
            }}
          >
            <option value="held_out">Held out</option>
            <option value="queue">Queue</option>
          </select>
        </label>
        <label>
          Scope
          <select
            value={scope}
            onChange={(event) => {
              const value = event.target.value;
              if (value === "all" || value === "tiny") setScope(value);
            }}
          >
            <option value="tiny">Tiny</option>
            <option value="all">All</option>
          </select>
        </label>
        <button type="submit">Start evaluation</button>
      </form>
      {notice ? <p>{notice}</p> : null}
      {runs.length === 0 ? (
        <p className="muted">No evaluations yet.</p>
      ) : (
        <ul className="score-list">
          {runs.map((item) => (
            <li key={item.run_id}>
              <Measures run={item} />
              <Link to={`/scoreboard/${item.run_id}`}>Open</Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function EvaluationDetail({ run }: Readonly<{ run: EvaluationRun }>) {
  return (
    <>
      <Measures run={run} />
      <ul className="score-claims">
        {run.claims.map((claim) => (
          <li key={claim.claim_id} className={claim.miss ? "miss" : undefined}>
            <Link to={`/claims/${claim.claim_id}`}>{claim.claim_id}</Link>
            <span>
              {claim.handler_outcome} {usd(claim.handler_payout)}
            </span>
            <span>
              {claim.letter ?? "not graded"} · Same grounds{" "}
              {check(claim.same_grounds)} · Same section{" "}
              {check(claim.same_section)}
            </span>
            <span>
              {claim.outcome ?? "refer"} {usd(claim.payout ?? 0)}
            </span>
            <span>{mark(claim)}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

function Measures({ run }: Readonly<{ run: EvaluationRun }>) {
  return (
    <p>
      Decision accuracy {percent(run.decision_accuracy)} · Accuracy{" "}
      {percent(run.accuracy)} · Cost of mistakes {usd(run.cost_of_mistakes)} ·
      Straight-through {percent(run.straight_through)} · Grade{" "}
      {run.grade === null ? "not graded" : run.grade.toFixed(2)} · Model cost
      per claim {usd(run.model_cost_per_claim)} · Time per claim{" "}
      {seconds(run.seconds_per_claim)} · Whole run{" "}
      {seconds(run.wall_clock_seconds)}
    </p>
  );
}

function check(value: number | null): string {
  return value !== null && value >= 0.5 ? "yes" : "no";
}

function mark(claim: EvaluationClaim): string {
  if (claim.miss) return "Miss";
  if (
    claim.outcome !== null &&
    claim.outcome === claim.handler_outcome &&
    claim.payout === claim.handler_payout
  ) {
    return "Exact";
  }
  return "";
}
