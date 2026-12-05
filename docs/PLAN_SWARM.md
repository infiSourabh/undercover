# Swarm plan

SIDENOTE (from the brief): For consistency with the course, please read `labs/week2day4.ipynb` and build the dispatcher in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

This plan follows that sidenote. The dispatcher is the lab's graph: a `DispatchState` with `operator.add` on `results`, a node that lists the claims, a conditional edge that returns one `Send` per claim, a worker node, and `max_concurrency` on the invoke config. There is no model in the dispatcher. The measures and the cost of a mistake are the lab's. Where the brief differs, the brief wins:

| The lab | This build, from the brief |
|---|---|
| `list_claims` returns a fixed list | It asks the backend for every queue claim left in progress and every waiting claim, oldest `submitted_on` first, claim id as the tiebreak |
| The worker is the claim agent, on the dispatcher's thread | The worker calls one function, `work_claim(claim_id, run_id)` in `agent/graph.py`. That is the only place the dispatcher touches the claim agent. Each claim keeps its own thread |
| One `RetryPolicy(max_attempts=3)` on any error | `retry_on` is only `ModelRateLimitError` and `ModelTimeoutError`. The harness lets those two through without settling the claim. Any other error releases the claim as today, and the same dispatch tries it once more |
| A failed node stops the run | The worker's `error_handler` leaves the claim in progress and the dispatch continues |
| The dispatcher can be checkpointed (the stretch) | The dispatcher saves nothing. Each claim saves its own, and the next dispatch finishes what a stopped one left |
| Cost is summed from the messages at the end | The claim graph records each model reply as it happens |
| Scores are a notebook table | The backend scores an evaluation from its own records. The agent's service never asks for the handlers' decisions |

`docs/PLAN.md`, `docs/PLAN_HARNESS.md` and `docs/PLAN_DURABLE.md` stay as they are. This file is the one we tick off.

## Where the brief and the code differ

- The brief drops `backend/instructions/queue.md`. The file on disk is `backend/instructions_queue.md`. That file goes, and so does the "Running the queue" half of the instructions page.
- The brief names `write_todos`. The to-do list in this code is `update_todos`, the `todos` table, `PUT /api/runs/{run_id}/todos` and the end-to-end test "the queue shows the to-do list for the current run". Those go.
- `docs/CODE_STANDARDS.md` stops at rule 6. The brief asks for rules 10 and 13, which in the course's longer list are the single path between services and keeping agent state off a global. Phase 6 adds those two rules, numbered 10 and 13. Rules 7–9 and 11–12 are not in this repo and this brief does not add them.
- `docs/SPEC.md` has no heading "working the queue". The paragraphs to change are "The pilot" and "What the team needs to see". "Rules" stays word for word, including the cap and "the agent chooses the order".
- The queue agent today keeps its run in a `ContextVar`. That goes with the queue agent. The run id travels on `DispatchState`, on the `Send` payload, and on `ClaimState`.

## How a dispatch moves

A dispatch is a run with no model. It works the queue claims whose status is `in_progress` or `waiting`, oldest submitted first. It does not take a copy, a held-out claim, a decided claim, a claim waiting for sign-off, or a claim left for a handler. It also skips a claim whose per-claim lock in the agent's service is already held, which is a claim the service is resuming after a sign-off.

| What happens | The claim | The run |
|---|---|---|
| The dispatch takes a waiting claim | Fresh attempt, new thread, attempts + 1 | Membership row stored |
| The dispatch takes an in-progress claim | Same thread, attempts unchanged | Same |
| Approve, decline, or refer at or under the limit | As today | Stays on the run |
| Approve over the limit | `waiting_for_sign_off`, graph paused | Stays on the run. The panel lists the payout |
| Handler signs off | As today: `in_progress`, service resumes, pay | A dispatch that is already running skips it while the lock is held |
| Rate limit or timeout | Not released. `RetryPolicy` runs the worker again, which carries on the same thread | After the attempts in the policy, `error_handler` leaves it `in_progress` for the next dispatch |
| Any other error | Released: `waiting` the first time, `left_for_handler` the second | The worker calls `work_claim` once more when the claim is `waiting` again. One bad claim does not raise out of the dispatch |
| The service process is killed | Claims stay `in_progress` with their threads | The run is still `running` until the next service start marks it `stopped`. The next dispatch carries those claims on |
| The dispatch finishes | | `finished`. The panel's summary is counted from the records |

An evaluation uses the same graph and the same `work_claim`. Its claims are copies. A copy that reaches `waiting_for_sign_off` counts as finished: the worker deletes that thread's checkpoint and does not wait. Nobody can sign a copy off.

The dispatcher graph, in the lab's shape:

```python
class DispatchState(TypedDict):
    run_id: str
    claims: list[str]
    results: Annotated[list, operator.add]


def fan_out(state: DispatchState):
    return [
        Send("work_claim", {"claim_id": claim_id, "run_id": state["run_id"]})
        for claim_id in state["claims"]
    ]
```

`list_claims` is the node before `fan_out`. `work_claim` is the worker. The compiled graph has no checkpointer. The invoke config is `{"max_concurrency": n}`. The worker's retry policy is `RetryPolicy(max_attempts=3, initial_interval=0.5, retry_on=(ModelRateLimitError, ModelTimeoutError))` from `langchain_core.exceptions`. Tests pass `initial_interval=0`, `max_interval=0` and `jitter=False` so they don't sleep. `add_node(..., error_handler=leave_in_progress)` uses LangGraph's `NodeError`. The handler returns a result and does not call release.

`work_claim` is the only function the dispatcher imports from the claim agent. It carries on an in-progress claim or starts a waiting one, as `work` does today, and it passes `run_id` into the claim graph. `ModelRateLimitError` and `ModelTimeoutError` propagate. Any other exception is released as today.

## Connections

The Supabase free plan allows 15 connections through the session pooler. Each process stays at 4, and a claim waits for a connection rather than failing:

| Process | Pool |
|---|---|
| Backend | SQLAlchemy, `pool_size=4`, `max_overflow=0`, unchanged |
| Agent service | one `ConnectionPool`, `max_size=4`, `timeout=None`, shared by every claim in the process |

`PostgresSaver` locks around its own reads and writes, so each call to `work_claim` builds a new `PostgresSaver` on that shared pool. `setup()` runs once. Without `DATABASE_URL` the process uses one `InMemorySaver`, which is what the tests share when they pretend to restart. The agent still reaches our tables only through the backend. During a live dispatch the backend's 4 plus the agent's 4 sit under the 12 connections the brief checks for.

## Cost, time, and the model

The default model becomes `openai/gpt-6-luna` with `reasoning_effort="low"`. `MODEL_NAME` still wins, and then `reasoning_effort` is left unset. A run stores the model name and the effort actually used: `low`, or `none` when it was left unset.

`ClaimState` gains `run_id`. The `agent` node and the `decide` node each read the reply's `response_metadata["token_usage"]`, as the lab reads `cost`, and post `prompt_tokens`, `completion_tokens` and `cost` to the backend with that `run_id`. A reply with no `token_usage` posts nothing, so a stub that never sets it stays quiet. A single claim worked from the command line or from "Work this claim" sends an empty `run_id`, and the row is stored with no run.

Working time is the time spent inside the claim graph's `invoke`. The pause at `interrupt()` returns from `invoke`, and the wait for a handler sits outside it, so it is not counted. A resume adds another segment to the same run. Failed attempts stay on the run they belonged to.

## Records and the API

Every new operation has an `operation_id`, a one-line docstring and no optional inputs. A response may still contain null. An empty `run_id` in a body means "no run".

The `runs` table becomes the record of a dispatch or an evaluation: `run_id`, `kind` (`dispatch` or `evaluation`), `n`, `set_name` (empty, `queue` or `held_out`), `scope` (empty, `all` or `tiny`), `model`, `reasoning` (`low` or `none`), `status` (`running`, `finished` or `stopped`), `started_at`, `finished_at`. `run_claims` stores the claims a run took, in order. `model_usage` stores one row per model reply. `claim_time` stores one row per working segment. `todos` and the free-text `summary` go. Seeding runs `DROP TABLE IF EXISTS todos` before `drop_all`, so a Supabase database created before this change loses the old table too.

Held-out claims go in `held_claims`, out of the queue. Their policies and customers are already in `policies.json` and `customers.json`. Handler decisions go in `handler_decisions` (`claim_id`, `outcome`, `payout`, `tiny`, `set_name`). No claim operation reads that table. Seed reads `data/evals/decisions.json`, `data/evals/held_out_claims.json` and `data/evals/held_out_decisions.json`, and still does not read `data/security/` or `data/evals/harder/`.

A copy is a row in `claims` with a new id (`EV-` plus eight hex characters), `source_claim_id` set to the original, `in_queue` false, status `waiting`, and no decision. Queue claims stay `in_queue` true with `source_claim_id` null. `list_claims` returns only `in_queue` claims, still `CLM-1001` through `CLM-1025`.

The mistake figures are the lab's. A claim with no decision is scored as a referral with payout 0.

- A matching decision costs the payout difference when both are approvals, and 0 otherwise.
- A wrongful decline costs $1,500.
- A wrongful approval costs the agent's payout, paid or not.
- Anything else, including a needless referral, costs $50.
- `decision_accuracy` is the share of matching decisions. `accuracy` also needs the payout within a dollar (`abs <= 1`). `straight_through` is the share whose decision is not a referral. Model cost per claim and time per claim are means over the evaluation's claims. The time for the whole run is `finished_at - started_at`.

| Method | Path | operation_id | Body | Who calls it |
|---|---|---|---|---|
| POST | `/api/claims/{claim_id}/usage` | `record_usage` | `{run_id, prompt_tokens, completion_tokens, cost}` | The model nodes |
| POST | `/api/claims/{claim_id}/time` | `record_time` | `{run_id, seconds}` | `work_claim` |
| POST | `/api/dispatches` | `start_dispatch` | `{n}` | The dashboard. The backend only forwards it |
| POST | `/api/evaluations` | `start_evaluation` | `{n, set_name, scope}` | The dashboard. The backend only forwards it |
| POST | `/api/runs` | `create_run` | `{kind, n, set_name, scope, model, reasoning}` | The agent's service, after it has accepted |
| POST | `/api/runs/stop` | `stop_running` | `{status}` | The service, on startup. `status` is `stopped` |
| POST | `/api/runs/{run_id}/claims` | `add_run_claims` | `{claim_ids}` | The list node, through the backend client |
| POST | `/api/runs/{run_id}/finish` | `finish_run` | `{status}` | The service, when the graph returns. `status` is `finished` |
| GET | `/api/dispatches/current` | `get_current_dispatch` | | The queue page. 404 when none |
| GET | `/api/runs/{run_id}/claims` | `list_run_claims` | | The dispatcher. For a dispatch: in progress and waiting, oldest first. For an evaluation: its unfinished copies |
| GET | `/api/evaluations` | `list_evaluations` | | The scoreboard, newest first, with the measures |
| GET | `/api/evaluations/{run_id}` | `get_evaluation` | | One evaluation, with each claim |

`n` is an integer from 1 to 25. `set_name` is `queue` or `held_out`. `scope` is `all` or `tiny`. A value outside that set is a 422. `GET /api/runs/current`, `PUT /api/runs/{run_id}/todos` and `POST /api/runs/{run_id}/summary` go. `GET /api/instructions` returns `{"claim": ...}` only.

`get_current_dispatch` returns the run, its claims in take order with each claim's current status, outcome and payout, the summed model cost, the working seconds, and the wall-clock seconds. When `status` is `finished` it also returns the summary fields, all counted from the claims and the usage rows: `approved`, `declined`, `referred`, `waiting_for_sign_off` (claim id and payout), `left_for_handler`, `still_in_progress`. Nothing writes that summary as prose.

`get_evaluation` returns the same measures as the list, plus one row per copy: `claim_id`, `source_claim_id`, the agent's outcome, payout and explanation, the handler's outcome and payout, `mistake_cost`, and `miss` when the decision differs or the payout is off by more than a dollar. The handler's reason is not in the response.

The agent's service, still at `UNDERCOVER_AGENT` or `http://127.0.0.1:8002`:

| Method | Path | operation_id | What it does |
|---|---|---|---|
| POST | `/dispatches` | `start_dispatch` | 202, or 409 while a dispatch or an evaluation is running. Then creates the run and works in the background |
| POST | `/evaluations` | `start_evaluation` | The same, with `{n, set_name, scope}` |

`run_claim` and `resume_claim` stay. On startup the service posts `stop_running` and then serves. The dashboard never calls the service. The claim agent has no tool that starts a run. The backend's message when the service is down stays `The agent isn't running.` with status 503.

Langfuse keeps one session per claim thread, `<claim>-<thread>`. When `run_id` is set, the trace metadata also carries `langfuse_tags: [run_id]`. Tracing stays off unless `LANGFUSE_PUBLIC_KEY` is set.

## What the screens do

The queue page keeps its counts and its rows. Above the rows, a handler sets N from 1 to 25, starting at 3, and presses **Start dispatch**. A 503 shows `The agent isn't running.` A 409 shows that a run is already going. The run panel lists each claim on the dispatch and its status. When the dispatch is finished it shows the summary fields, the model cost in US dollars and the wall-clock time. The page keeps polling once a second.

The instructions page shows the claim instructions only. There is still no text field.

`/scoreboard` lists evaluations, newest first, with the seven measures. A handler starts one by choosing the set (the queue, or the held-out set), the scope (all of it, or the five `tiny` claims) and N, again from 1 to 25 starting at 3. Opening an evaluation shows each claim, the handler's decision and payout beside the agent's, a miss marked on Raspberry and a match on Sea Green, and a link to the claim page.

A copy's claim page has no sign-off form and no handler select. `sign_off_claim` on a copy is a 409. "Work this claim" stays for a queue claim.

Money stays in US dollars with cents. Claim ids and money stay in JetBrains Mono. No new chrome: no edge border, no top line, no gradient.

## Phase 1: The model, the cost and the time

Change the default model and record every model reply and every working segment. The queue agent is still here at the end of this phase.

- [x] `test_model_name` expects `openai/gpt-6-luna` at `reasoning_effort="low"`, and `MODEL_NAME=openrouter/free` still leaves the effort unset.
- [x] A stub reply whose `response_metadata["token_usage"]` is `prompt_tokens` 10, `completion_tokens` 4 and `cost` 0.02 posts one usage row on `CLM-1001` with those figures and an empty `run_id`. A second reply adds a second row.
- [x] A stub reply with no `token_usage` adds no usage row, and the claim still decides.
- [x] `work("CLM-1001")` on a stub records a working time greater than 0, and a run that pauses at sign-off records a segment for the first `invoke` only. Resuming after the sign-off adds a second segment and does not add the time the test waited in between.
- [x] Usage posted with `run_id` `run-1` is summed on that run and is not included in the empty-run total.
- [x] `POST /api/claims/CLM-1001/usage` without `cost` is 422. The OpenAPI spec lists `record_usage` and `record_time` with no optional inputs.
- [x] With `LANGFUSE_PUBLIC_KEY` unset, the config still has no callback. The source of `agent/graph.py` and `agent/tools.py` does not mention `evals`.
- [x] `uv run pytest -q` passes at 80% coverage with `.env` moved out of the way.

## Phase 2: The dispatcher replaces the queue agent

Add `agent/dispatcher.py` and delete the queue agent. The dashboard cannot start a dispatch yet. It also no longer depends on the to-do list, so the checks stay green.

`uv run -m agent CLM-1001` works that claim, with no run id. `uv run -m agent` and `uv run -m agent 5` print one usage line and exit without working the queue. The per-claim lock, `run_claim` and `resume_claim` stay.

The list node reads `GET /api/runs/{run_id}/claims` and drops any claim id the service passes as busy. The worker calls `work_claim` and, when that claim is `waiting` afterwards, calls it once more. `leave_in_progress` handles `NodeError` and does not release the claim.

The queue page loses the to-do panel and shows no run panel yet. The instructions page shows only the claim instructions. The end-to-end to-do test goes. `backend/instructions_queue.md` goes.

- [x] A dispatcher invoked with a stub harness and N=2 on four claims never has more than two harness calls in progress at once, and it finishes all four. The invoke config's `max_concurrency` is 2.
- [x] The claims it asks the backend for are the in-progress and waiting queue claims, oldest `submitted_on` first. A decided claim, a claim waiting for sign-off, and a claim left for a handler are absent. A claim id passed as busy is absent.
- [x] A harness that raises `ModelRateLimitError` once and then succeeds is called again for the same claim. The claim has one decision, the same `thread_id`, and attempts unchanged. `release` is not called for that error.
- [x] A harness that always raises `ModelRateLimitError`, with the test retry policy, leaves the claim `in_progress` with attempts unchanged and no decision. A second claim in the same dispatch still finishes. The dispatch itself returns.
- [x] A harness that raises `RuntimeError` sends the claim back to `waiting` and is called once more. The second `RuntimeError` leaves it for a handler. Another claim in that dispatch is decided.
- [x] Two `work_claim` calls under a patched `PostgresSaver` construct two savers and one shared pool. With no `DATABASE_URL`, a rate-limit retry on one `InMemorySaver` still resumes the same thread.
- [x] The pool used for `DATABASE_URL` is `max_size=4` and `timeout=None`. A backend test of the engine is unchanged at pool size 4.
- [x] `agent/main.py` no longer imports `create_agent` or the queue middleware. `GET /api/instructions` returns the claim text only. `GET /api/runs/current` and the to-do route are gone. `uv run pytest -q` and `npm run check:ts` pass, and the Playwright queue test no longer looks for a to-do list.
- [x] The source of `agent/dispatcher.py` and `agent/graph.py` does not mention `evals`.

## Phase 3: Starting a dispatch from the dashboard

The service accepts a dispatch, creates it through the backend, and runs the graph in the background. The queue page can start one and watch it.

On startup the service marks every `running` run `stopped` before it accepts work. A second `POST /dispatches` or `POST /evaluations` while the in-process flag is set returns 409 and creates nothing. The flag clears when the graph returns, including when a worker uses the error handler. The backend's `start_dispatch` posts `{n}` to the service and writes no run row of its own.

The stand-in at `e2e/agent_stand_in.ts` records each post's path and parsed body. The sign-off test still finds `/claims/CLM-1002/resume`.

- [x] `POST /api/dispatches` with `{"n": 3}` against a service whose graph is stubbed returns 202, and the backend then has one dispatch run with `n` 3, `kind` `dispatch`, the model name and `reasoning` `low`. Its claims are the waiting queue, oldest first.
- [x] A second `POST /api/dispatches` before the first graph returns is 409, and there is still one run. After the first finishes, a new post is accepted.
- [x] With `UNDERCOVER_AGENT` on a closed port, `POST /api/dispatches` is 503 and the detail is `The agent isn't running.` No run row is written.
- [x] Restarting the service test client marks a `running` dispatch `stopped`.
- [x] A stubbed dispatch that approves one claim, declines one, refers one, leaves one over the limit and leaves one in progress produces a finished summary with those counts, the over-limit claim and its payout under `waiting_for_sign_off`, and the unfinished claim under `still_in_progress`. The model cost is the sum of the usage rows posted with that `run_id`, including a failed attempt's row.
- [x] A dispatch whose harness tags the trace config puts `langfuse_tags` of `[run_id]` on the config when the Langfuse key is set, and omits the tag when `run_id` is empty. The session id is still `<claim>-<thread>`.
- [x] Vitest renders the queue with N starting at 3, and after a mocked current dispatch shows the claim id, its status, `Approved` 1, the waiting payout, the model cost and the wall-clock time.
- [x] Vitest shows `The agent isn't running.` when the start post returns 503, and does not clear the queue.
- [x] Playwright: starting a dispatch at 3 reaches the stand-in at `/dispatches` with body `{"n": 3}`. The queue page then shows a dispatch the test finishes through the API, including the summary.
- [x] `npm run check` passes with `.env` moved out of the way.

## Phase 4: Evaluations

Seed the answer key and the held-out claims, copy claims for an evaluation, and score the copies. The scoreboard page comes in the next phase. The service can already accept `POST /evaluations` from phase 3; this phase makes that path create copies and run the same dispatcher.

The backend creates the copies inside `create_run` when `kind` is `evaluation`. `scope` `tiny` copies the five claims whose `tiny` flag is true. The service receives the new claim ids back from `list_run_claims` and never receives an outcome or a payout from `handler_decisions`.

When `work_claim` finishes a copy at `waiting_for_sign_off`, it deletes that thread from the saver. The copy stays `waiting_for_sign_off` so the decision remains readable.

The hand-worked fixture, inserted by the test rather than read from the answer key:

| Handler | Agent | Mistake |
|---|---|---|
| approve 100 | approve 100.50 | 0.50 |
| approve 200 | decline 0 | 1500 |
| decline 0 | approve 80 | 80 |
| refer 0 | refer 0 | 0 |
| approve 50 | no decision | 50 |

Five claims, so `decision_accuracy` is 0.4, `accuracy` is 0.4, `cost_of_mistakes` is 1630.50 and `straight_through` is 0.6. Usage costs 0.10, 0.20, 0.30, 0.40 and 0.50 give a model cost per claim of 0.30. Working times 4, 6, 8, 10 and 12 seconds give 8 seconds per claim. A run whose `started_at` and `finished_at` are 12 seconds apart reports 12 seconds for the whole run.

- [ ] After seed, `GET /api/claims` is still the 25 queue claims. A direct count of `held_claims` is 25 and of `handler_decisions` is 50, with five `tiny` rows on each set. `CLM-1101` is not in the queue. The seed-files test allows the three eval files and still rejects `security` and `harder`.
- [ ] Creating an evaluation for `queue` / `tiny` makes five copies. Each has a new id, `source_claim_id` set to the original, `in_queue` false and status `waiting`. The queue claims are unchanged, including any decision they already had.
- [ ] `GET /api/claims/EV-...` for a copy contains the story and none of the handler fields. A search of that JSON for the handler's outcome and payout, as stored for the source claim, finds them only inside the copy's own decision once the agent has written one, never beside a handler label. The response has no `reason` from the answer key.
- [ ] `POST /api/claims/{copy}/sign-off` is 409. The claim page source renders no sign-off control when `source_claim_id` is set. Vitest covers that.
- [ ] A copy the stub approves for 1150 ends `waiting_for_sign_off`, the evaluation treats it as finished, and the saver has no checkpoint for its thread.
- [ ] The fixture above, scored by `get_evaluation`, matches the figures in the table. An evaluation that the service marks `stopped` is returned with status `stopped` and the measures of whatever was decided.
- [ ] A dispatch after an evaluation does not take the copies or the held-out claims. The queue's claim ids and statuses are the same before and after the evaluation.
- [ ] The agent's service test for an evaluation stubs the dispatcher and asserts it was given the copy ids only. The service module's source does not mention `handler_decisions` or `evals`.
- [ ] `uv run pytest -q` passes at 80% coverage with `.env` moved out of the way.

## Phase 5: The scoreboard

Add `/scoreboard` and the navigation link. The page reads `GET /api/evaluations` and `GET /api/evaluations/{run_id}`. Starting an evaluation posts `POST /api/evaluations`. A 503 and a 409 use the same sentences as the dispatch button.

- [ ] Vitest lists two evaluations newest first, with `decision_accuracy`, `accuracy`, the cost of mistakes, the straight-through rate, model cost per claim, time per claim and the time for the whole run, formatted as percentages, US dollars and seconds.
- [ ] Vitest opens one evaluation and shows the handler's `approve` / `$100.00` beside the agent's `decline` / `$0.00`, marks that row as a miss, marks an exact match, and links the claim id to `/claims/{claim_id}`.
- [ ] Vitest starts an evaluation with the held-out set, the tiny scope and N=5, and shows `The agent isn't running.` on a 503.
- [ ] Playwright: starting that evaluation reaches the stand-in at `/evaluations` with `n` 5, `set_name` `held_out` and `scope` `tiny`.
- [ ] Playwright: an evaluation the test writes through the API appears on the scoreboard with the fixture's `cost_of_mistakes` of `$1,630.50`, and its claim link opens the copy with no sign-off form.
- [ ] The queue page's counts are unchanged by that evaluation.
- [ ] `npm run check` passes with `.env` moved out of the way.

## Phase 6: The documents and the live runs

Reseed once, then run the live checks below in this order, with `npm run dev` up and `MODEL_NAME` unset so the model is `openai/gpt-6-luna`. Do not reseed between them. The browser checks use the browser in this session.

`docs/SPEC.md`: in "The pilot", say that a dispatch works every claim left in progress and every waiting claim, oldest submitted first, with up to N claim agents at once, and that code chooses the claims. Keep the sign-off and the recovery sentences. In "What the team needs to see", replace the to-do bullet and the queue-instructions bullet with the dispatch panel, its summary, and the scoreboard. Leave "Rules" unchanged.

`docs/TECH_STACK.md`: the fifth part of the agent is `agent/dispatcher.py`. Replace the queue-agent paragraph with the dispatcher, the per-claim saver, the pool of 4, the default model, usage and time, and the service's dispatch and evaluation routes.

`docs/PROCESS.md`: a live run is a dispatch started from the dashboard, not `uv run -m agent 5`. `uv run -m agent CLM-1001` still works one claim.

`docs/CODE_STANDARDS.md`, added as written:

```
10. One way to reach each service. The dispatcher calls the claim agent only through `work_claim`. The backend calls the agent's service only through `backend/agent_service.py`. The dashboard calls the agent only through the backend.

13. The run a claim belongs to is passed on the graph state. It is not a context variable or a global.
```

`docs/STATUS.md`: how to start a dispatch and an evaluation, the model default, and what the scoreboard shows.

- [ ] After one `npm run seed`, the queue has 25 waiting claims. Start a dispatch at N=3 and, once at least one claim is in progress, `kill -9` every process from `lsof -ti tcp:8002`. On Windows the same step is `Get-NetTCPConnection -LocalPort 8002` and `Stop-Process -Force` on those process ids. `npm run dev` stops the rest. Start `npm run dev` again. The stopped dispatch shows as stopped.
- [ ] A dispatch at N=25 then carries on the claims left in progress with the same `thread_id` and the same attempts, and works the rest. The claims' start times show 25 at once. The run's wall-clock time is well under the sum of its claims' working times. Claims that were worked from the start take about as long as the claims did at N=3. If they are slower, the notes at the end of this file say where the time went, with the pools still at 4. A claim held for sign-off waits, and signing off on the dashboard pays it within five seconds. No claim fails for want of a database connection.
- [ ] During that dispatch, `SELECT count(*) FROM pg_stat_activity WHERE usename = 'postgres'` is 12 or fewer.
- [ ] An evaluation of the queue set at N=25, and one of the held-out set's five tiny claims at N=5, appear on the scoreboard with every measure. The queue page's five status counts are the same before and after the two evaluations.
- [ ] Through Langfuse's API, the claims of the N=25 dispatch are returned together by its tag, and each trace's session is still `<claim>-<thread>`.
- [ ] `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/CODE_STANDARDS.md` and `docs/STATUS.md` match the product. The three earlier plans are unchanged.
- [ ] With `.env` moved out of the way, `npm run check` passes: ruff, pyright, pytest at 80% coverage, ESLint, Prettier, tsc, vitest at 80% coverage, and Playwright.
