import { useEffect, useState } from "react";
import { getJson, postJson } from "./api";
import { useSession } from "./useSession";
import { usd } from "./format";
import type { Handler } from "./types";

const CANNOT = "You can't sign off a payout over the limit.";

interface Scores {
  accuracy: number;
  grade: number | null;
  cost_per_claim: number;
  seconds_per_claim: number;
}

interface Proposal {
  tool: string;
  model: string;
  reasoning_effort: string;
  reason: string;
  diff: string;
}

interface RoundRow {
  round_id: string;
  stage: string;
  verdict: string;
  why: string;
  cost: number;
  before: Scores | null;
  after: Scores | null;
  proposal: Proposal | null;
}

interface RoundsBody {
  rounds: RoundRow[];
  chart: { version: number; accuracy: number; grade: number | null }[];
}

function press(setPending: (action: string) => void, action: string) {
  return () => {
    setPending(action);
  };
}

function ProposalView({
  lines,
  senior,
  setPending,
}: Readonly<{
  lines: string[];
  senior: boolean;
  setPending: (action: string) => void;
}>) {
  return (
    <section>
      <h3>Proposal</h3>
      {lines.map((line, index) => (
        <p
          key={`${String(index)}-${line}`}
          data-diff={line.startsWith("+") ? "added" : "removed"}
        >
          {line}
        </p>
      ))}
      {senior ? (
        <>
          <button type="button" onClick={press(setPending, "approve")}>
            Approve
          </button>
          <button type="button" onClick={press(setPending, "reject")}>
            Reject
          </button>
        </>
      ) : null}
    </section>
  );
}

async function send(action: string, roundId: string): Promise<void> {
  if (action === "start") {
    await postJson("/api/rounds", {});
    return;
  }
  if (action === "stop") {
    await postJson(`/api/rounds/${roundId}/stop`, {});
    return;
  }
  if (action === "approve") {
    await postJson(`/api/rounds/${roundId}/approve`, {});
    return;
  }
  await postJson(`/api/rounds/${roundId}/reject`, {
    reason: "Not this change.",
  });
}

function scores(band: Scores | null): string {
  if (band === null) return "not scored yet";
  const grade = band.grade === null ? "no grade" : band.grade.toFixed(2);
  return `${(band.accuracy * 100).toFixed(0)}% accuracy, grade ${grade}`;
}

function diffLines(diff: string): string[] {
  return diff
    .split("\n")
    .filter((line) => line.startsWith("+") || line.startsWith("-"));
}

function useRounds(): [
  RoundsBody | null,
  string,
  (action: string) => void,
  string,
] {
  const [body, setBody] = useState<RoundsBody | null>(null);
  const [problem, setProblem] = useState("");
  const [pending, setPending] = useState("");
  useEffect(() => {
    let live = true;
    const load = (): void => {
      getJson<RoundsBody>("/api/rounds")
        .then((next) => {
          if (live) setBody(next);
        })
        .catch(() => {
          if (live) {
            setProblem("The rounds could not be loaded. Reload the page.");
          }
        });
    };
    load();
    const timer = window.setInterval(load, 1000);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, []);
  return [body, problem, setPending, pending];
}

function useSenior(): boolean | null {
  const session = useSession();
  const [senior, setSenior] = useState<boolean | null>(null);
  useEffect(() => {
    void getJson<Handler[]>("/api/handlers").then((handlers) => {
      const mine = handlers.find((handler) => handler.email === session?.email);
      setSenior(mine?.can_approve_over_limit === true);
    });
  }, [session?.email]);
  return senior;
}

function currentRound(body: RoundsBody | null): RoundRow | undefined {
  return body?.rounds[0];
}

function proposalDiff(round: RoundRow | undefined): string {
  return round?.proposal?.diff ?? "";
}

function roundRows(body: RoundsBody | null): RoundRow[] {
  return body?.rounds ?? [];
}

function chartPoints(body: RoundsBody | null): RoundsBody["chart"] {
  return body?.chart ?? [];
}

function confirm(action: string, roundId: string, clear: () => void): void {
  clear();
  void send(action, roundId);
}

export function ImprovementPage() {
  const [body, problem, setPending, pending] = useRounds();
  const senior = useSenior();
  const current = currentRound(body);
  const lines = diffLines(proposalDiff(current));
  const rounds = roundRows(body);
  const chart = chartPoints(body);

  return (
    <main>
      <header className="page-header">
        <h2>Improvement</h2>
        <p>Start a round, approve a change, and see whether it was kept.</p>
      </header>
      {problem ? <p>{problem}</p> : null}
      {senior === true ? (
        <button type="button" onClick={press(setPending, "start")}>
          Start round
        </button>
      ) : null}
      {senior === false ? <p>{CANNOT}</p> : null}
      {current ? <p>{current.stage}</p> : <p>No rounds yet. Start a round.</p>}
      {current?.proposal ? (
        <ProposalView
          lines={lines}
          senior={senior === true}
          setPending={setPending}
        />
      ) : null}
      {senior === true && current ? (
        <button type="button" onClick={press(setPending, "stop")}>
          Stop round
        </button>
      ) : null}
      <table>
        <thead>
          <tr>
            <th>Stage</th>
            <th>Before</th>
            <th>After</th>
            <th>Verdict</th>
            <th className="num">Cost</th>
          </tr>
        </thead>
        <tbody>
          {rounds.map((round) => (
            <tr key={round.round_id}>
              <td>{round.stage}</td>
              <td>{scores(round.before)}</td>
              <td>{scores(round.after)}</td>
              <td>
                {round.verdict} {round.why}
              </td>
              <td className="num">{usd(round.cost)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <svg aria-label="Held-out scores">
        {chart.map((point, index) => (
          <circle
            key={point.version}
            data-version={point.version}
            cx={24 + index * 48}
            cy={40}
            r={5}
          />
        ))}
      </svg>
      {pending ? (
        <div role="dialog" aria-label="Confirm round">
          <p>Confirm this {pending}.</p>
          <button
            type="button"
            onClick={() => {
              confirm(pending, current?.round_id ?? "", () => {
                setPending("");
              });
            }}
          >
            Confirm
          </button>
        </div>
      ) : null}
    </main>
  );
}
