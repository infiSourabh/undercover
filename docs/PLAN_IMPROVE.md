# Improve plan

SIDENOTE (from the brief): For consistency with the course, please read `labs/week2day5.ipynb` and build the judge, the configuration's versions and the improver in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

This plan follows that sidenote. The judge is Jev, called with the lab's three questions. A configuration is the claim agent's instructions, model and reasoning effort, kept in versions. The improver is a LangChain `create_agent` whose tools are the lab's four, named `read_results`, `propose_change`, `run_evaluation` and `propose_recipe`, paused by `HumanInTheLoopMiddleware` on the two propose tools. The keep-or-roll-back rule is the lab's comparison. Where the brief differs, the brief wins:

| The lab | This build, from the brief |
|---|---|
| Versions, recipes, rounds and scores live in notebook lists | They are records the backend owns. Seeding makes version 1 of each and empties the rounds |
| The handler approves in the next notebook cell | A handler approves or rejects on the Improvement page. Nothing the improver proposes takes effect until then |
| `propose_change` checks the models allowed after the tool is approved | A proposal outside the models allowed goes back to the improver without reaching a handler. `InterruptOnConfig.when` returns false for that call, and the tool answers with the lab's refusal |
| One budget for the notebook, checked once for three runs | A spending limit per round, snapshotted when the round starts. It covers the improver, the judge and every evaluation, the opening ones included |
| The improver sees the handlers' reasons in the notebook | The judge and that view stay in the backend. The held-out set's reasons never leave it. The claim agent still has no way to either set |
| The lab's prompt says the claim agent does not see the manual or the claim history | The improver is told what this product's claim agent works from: its instructions, the policy wording and the claims manual, the claim, the policy and the customer's earlier claims, and its tools for searching and reading sections and working out a payout. A change never names a claim |
| The recipe is the whole system prompt, as a numbered list | The recipe stays the lab's numbered list, stored as data. The instructions around it are a goal and the rules that bind |

`docs/PLAN.md`, `docs/PLAN_HARNESS.md`, `docs/PLAN_DURABLE.md` and `docs/PLAN_SWARM.md` stay as they are. This file is the one we tick off.

## Where the brief and the code differ

- There is no `agent/api.py`. The claim agent's HTTP client is `backend()` in `agent/tools.py`. The improver's calls go in `agent/improver_api.py`. `test_the_agent_cant_read_the_scoreboard` reads `agent/tools.py` and fails if it mentions evaluations, scores, handler decisions or rounds.
- `handlers.email` is already stored. Seeding only changes `can_approve_over_limit` to false for Marcus Oyelaran and Priya Raman in `data/handlers.json`.
- `styles.css` already paints dark mode from `data-theme`. It does not use `prefers-color-scheme`. The Settings page adds the computer's appearance by resolving that media query onto `data-theme`. Until a handler chooses, the page stays dark, which is how the dashboard opens today.
- A run records reasoning effort `none` when `MODEL_NAME` is set. Luna also has `none` as a real level, so an unset effort is recorded as `default`.
- The one-run refusal is `A run is already going.` It will name what is running: a dispatch, an evaluation, or a round.
- `agent/tools.py` waits 60 seconds for the backend, not 30. Grading runs inside `finish_run` and stays under 20 seconds, inside that wait.
- `docs/CODE_STANDARDS.md` has rules 1–6, 10 and 13. Phase 5 adds rule 7 and rule 14, numbered as in the brief, and extends rule 13. Rules 8, 9, 11 and 12 are not in this repo and this brief does not add them.
- The lab's tolerance on time was measured without a database. This product's claims take longer. The seeded noise and tolerance stay the lab's numbers. The live check reports how far version 1's two held-out runs moved, beside those numbers. The numbers are not retuned.

## How a round moves

Only one round is open at a time. A round works to the settings stored on it when it starts, so a later change to the floors, the noise, the tolerance, the spending limit or the agents at once does not touch it.

A version's scores are the averages of the whole-set evaluations that rounds ran on it. An evaluation a handler starts on the Scoreboard, and a tiny one, do not count. Accuracy in that average is the scoreboard's `accuracy`: the decision matches and the payout is within a dollar. The grade is the mean of the claims the judge graded. Cost per claim is the claim agent's model cost, not the judge's. Time per claim is unchanged.

The current version needs one whole-set evaluation on the queue set and two on the held-out set. A round runs whichever of those three it does not yet have, then starts the improver.

| Where the round has got to | What is happening | The current version |
|---|---|---|
| First evaluations, 1, 2 or 3 of 3 | The opening runs, through the dispatcher, in this same process | Unchanged |
| The improver is working | `read_results`, then a proposal | Unchanged |
| A change is waiting for approval | The lock is free. A dispatch or a Scoreboard evaluation can run | Unchanged. The proposal is not a version yet |
| The handler rejects it | The reason is the tool message the improver sees. It may propose again | Unchanged |
| The handler approves it | `propose_change` then saves the version and `run_evaluation` runs it once on the queue set and twice on the held-out set | Still the previous version until the verdict |
| Evaluations, 1, 2 or 3 of 3 | Those three runs | Unchanged until the verdict |
| The verdict | The backend keeps it or rolls it back | A kept version becomes the current version. A rolled-back one stays stored and is not current |
| A recipe is waiting for approval | Same pause, shown as a diff of the recipe | Whichever the verdict left |
| Finished | The improver proposed nothing, or the recipe step ended | As the verdict left it. No version tried when there was no proposal |
| Stopped before the verdict | A handler stopped it, or the service restarted while it was working | Left as it was. A version already saved and not yet judged does not become current |
| Stopped after the verdict | A handler stopped it while the recipe was waiting, or during the recipe step | The verdict stands |

A round waiting for approval survives a restart: its thread id is new for that round, and its checkpointer is a `PostgresSaver` on the same pool as the claim agent, saving with `durability="sync"`. On startup the service stops a round whose stage is still work (the opening runs, the improver working, or the later evaluations) and leaves a round that is waiting for a handler. Seeding deletes the checkpoint tables and empties the rounds, and the new thread id means a reseed never resumes an old round.

While the improver is working, or while its evaluations run, the service holds the one-run lock. Those evaluations call `dispatcher.dispatch` directly, in a fresh `contextvars.Context`, so the dispatcher's graph, which has no checkpointer, does not write into the improver's thread. They are not a second start, and the lock does not refuse them. A start, an approval or a rejection while a dispatch, a Scoreboard evaluation or a stretch of the improver's work is running is a 409 whose `detail` names what is running, and an approval or a rejection in that case writes nothing.

Stopping writes `stopped` on the round first. The backend then refuses any later record from that round. The service starts no more claims or model calls for it, and releases the lock when the work already in hand ends.

## The rule that keeps or rolls back

The lab's comparison, on the average of the new version's held-out runs against the average of the current version's. Cost and time are fractions of the old value. Accuracy and the grade are differences.

A version with no grade is rolled back, reason `it has no grade`. A run with no graded claims has no grade. Otherwise, with the round's own floors, noise and tolerance:

- missing a floor rolls it back: `it missed the objectives on accuracy`
- a measure worse than its tolerance rolls it back: `seconds_per_claim got worse`
- nothing better than its noise rolls it back: `no score improved by more than the noise`
- otherwise it is kept: `accuracy improved`

The tests use one current average, accuracy 0.80, grade 2.00, cost per claim 0.010, time per claim 10, and the seeded noise and tolerance.

| New held-out average | Verdict | Why |
|---|---|---|
| 0.92, grade 2.00, cost 0.012, time 12 | Kept | accuracy improved by 0.12, cost is 1.2 times and time is 1.2 times, both inside tolerance |
| 0.84, grade 2.10, cost 0.009, time 9 | Rolled back | no score improved by more than the noise |
| 0.92, grade 2.00, cost 0.012, time 13 | Rolled back | time is 1.3 times, past the 0.25 tolerance |
| accuracy 0.50, grade 2.00, cost 0.010, time 10 | Rolled back | it missed the floor of 0.60 |
| grade missing | Rolled back | it has no grade |

An evaluation the round cannot afford, or one the limit stops, rolls the version back the same way. The current version does not change.

## The spending limit

Seeded at $0.50. Prices in `data/models.json` are dollars per million tokens.

An evaluation's estimate is its claim count times the highest cost per claim already stored for that model. A model with no runs yet uses the current model's highest cost per claim, multiplied by the larger of the two price ratios, input and output. When nothing has a cost yet, the estimate is 0 and the per-claim check is what stops the round.

`run_evaluation` refuses before it creates a run when that estimate is more than what the round has left. The tool result is `Refused: the evaluation could cost about $0.25 and $0.20 of the spending limit is left.` Once the round has spent the limit, the dispatcher starts no further claim in its evaluations. That evaluation is `stopped`. The judge's cost and the improver's own `usage.cost` count toward the same limit.

The credit limit on the OpenRouter key, set at the end of the lab, is left as it is. This plan does not change it.

## Sign-in

The dashboard signs in with `@supabase/supabase-js` and `signInWithPassword`. There is no sign-up. `dashboard/src/auth.ts` is the only module that constructs the client. It reads `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`.

`npm run dev` loads those from the repo `.env`. `dashboard/vite.config.ts` points `envDir` at the repo root only for the dev script. Vitest and Playwright leave `envDir` at `dashboard/`, which has no `.env`, so `npm run check` does not read the repo file. Playwright passes its own `VITE_` values on the dashboard process.

Every page except `/sign-in` needs a session. The header shows the handler's name and Sign out. `postJson` sends the access token on the actions below. A 401 returns to `/sign-in`.

The backend reads `VITE_SUPABASE_URL` once, when the app is created, and checks the token with PyJWT's `PyJWKClient` against `{VITE_SUPABASE_URL}/auth/v1/.well-known/jwks.json`, audience `authenticated`. It finds the handler by the token's email. `uv add "pyjwt[crypto]"` adds the package. No Supabase secret is used. The agent's calls under `/api/runs` and the service's own writes stay open until Week 3.

The end-to-end auth stand-in, `e2e/auth_stand_in.ts` on port 8004, signs RS256 tokens for the three handler emails, serves the public key, and answers the browser's cross-origin checks. Unit tests point `VITE_SUPABASE_URL` at a fixture that does the same. Neither calls Supabase.

Dana Whitfield can sign off over the limit, and only she can start or stop a round, approve or reject a proposal, or change a setting. Marcus Oyelaran and Priya Raman cannot. When they open a held payout, a round or the settings, the page says they can't and why: they can't sign off a payout over the limit. The backend answers 403 with that reason as well.

## What is stored

`data/improvement.json` seeds the lab's values: accuracy floor 0.60, grade floor 1.0, noise 0.10, 0.15, 0.15 and 0.15, tolerance 0.10, 0.15, 1.0 and 0.25, spending limit 0.50, and 25 agents at once. The approval limit is seeded from `data/company.json` at $1,000. `data/models.json` lists the lab's three models with their efforts and prices:

| Model | Efforts | Per million, in / out |
|---|---|---|
| `openai/gpt-6-luna` | none, low, medium | $0.10 / $0.50 |
| `google/gemini-3.5-flash-lite` | minimal, low | $0.30 / $2.50 |
| `deepseek/deepseek-v4.1-flash` | low | $0.30 / $1.20 |

With `MODEL_NAME` set, that model is the only one allowed, at effort `default` and a price of 0. The claim agent and the improver use it. The judge is not called, and claims show as not graded. A round needs more requests than the free models allow in a day, so those students build and test everything and do not run a live round.

`backend/recipe.md`, beside `backend/instructions_claim.md`, is the lab's first recipe, word for word. Seeding copies it into recipe version 1 and copies the instructions file into configuration version 1 with `openai/gpt-6-luna` at low effort. After seeding, the database is what the agent reads. The files are only the seed of version 1.

`handler_decisions` gains `reason` and `reference`, seeded from `data/evals/`. The claim routes do not return them.

A decision stores the approval limit in force when it was recorded. Pay and sign-off use that stored limit. A later change applies to the next decision.

A run stores the configuration version it used. A dispatch and a Scoreboard evaluation use the current version. A round's evaluation uses the version under test, which is the current version for the opening runs.

## API

Every new operation has an `operation_id`, a one-line docstring and no optional inputs. Errors use FastAPI's `detail`. 401 when the token is missing or invalid, 403 when this handler can't, 409 when the move is not allowed.

Handler actions, each requiring the access token:

| Method | Path | operation_id | Body |
|---|---|---|---|
| POST | `/api/claims/{claim_id}/sign-off` | `sign_off_claim` | none. The handler is the token |
| POST | `/api/dispatches` | `start_dispatch` | unchanged |
| POST | `/api/evaluations` | `start_evaluation` | unchanged |
| POST | `/api/rounds` | `start_round` | none. Forwards to the service and writes no round |
| POST | `/api/rounds/{round_id}/stop` | `stop_round` | none. Marks the round stopped, then tells the service |
| POST | `/api/rounds/{round_id}/approve` | `approve_proposal` | none. Forwards the handler. Writes no decision |
| POST | `/api/rounds/{round_id}/reject` | `reject_proposal` | `{reason}` |
| PUT | `/api/settings` | `update_settings` | every setting, all required |

The service writes these, with no token, the way it writes runs. A record for a stopped round is a 409.

| Method | Path | operation_id | Body |
|---|---|---|---|
| POST | `/api/rounds/record` | `create_round` | `{thread_id}` |
| POST | `/api/rounds/{round_id}/record` | `record_round` | `{stage, done, of, proposal}` |
| POST | `/api/rounds/{round_id}/decision` | `record_decision` | `{handler_id, decision, reason}` |
| POST | `/api/configurations` | `save_configuration` | `{instructions, model, reasoning_effort, reason, handler_id}` |
| POST | `/api/recipes` | `save_recipe` | `{recipe, reason, handler_id}` |
| POST | `/api/rounds/{round_id}/usage` | `record_round_usage` | `{cost}` |
| POST | `/api/rounds/{round_id}/verdict` | `record_verdict` | `{version, kept, why, before, after}` |

Reads, open to the dashboard and, where noted, to the claim agent:

| Method | Path | operation_id | Who |
|---|---|---|---|
| GET | `/api/configurations` | `list_configurations` | the Configuration page. Current version, every version, its held-out scores, and the diff from the one before |
| GET | `/api/configurations/{version}` | `get_configuration` | the claim agent. Instructions, model and reasoning effort only. No scores |
| GET | `/api/settings` | `get_settings` | the Settings page, including the models allowed |
| GET | `/api/rounds` | `list_rounds` | newest first, with the chart's held-out accuracy and grade |
| GET | `/api/rounds/{round_id}` | `get_round` | the stage, the proposal and its diff, the scores, the verdict, the cost |
| GET | `/api/rounds/{round_id}/results` | `read_round_results` | the improver only. Both sets' scores, and from the latest whole-set queue evaluation the wrong claims and the five right ones with the lowest grades. The held-out set contributes its scores and nothing else |

The service's new routes, all through `backend/agent_service.py`:

| Method | Path | operation_id |
|---|---|---|
| POST | `/rounds` | `start_round` |
| POST | `/rounds/{round_id}/approve` | `approve_proposal` |
| POST | `/rounds/{round_id}/reject` | `reject_proposal` |
| POST | `/rounds/{round_id}/stop` | `stop_round` |

`record_round`'s `proposal` is a JSON object the service sends on every record: empty when there is nothing waiting, or the tool name and its arguments when the improver is paused. The backend computes the diff with `difflib.unified_diff` and does not trust a diff the service sends.

## The judge

`backend/judge.py` is the only module that calls Jev. The model is `typesafe/jev-1.13`, through `OpenRouter.alpha.decisions.create`, with the lab's rubric and the three questions `grade`, `same_grounds` and `same_section`. The state is the handler's decision, reason and reference beside the agent's decision, reason and section.

The letter is the level with the highest probability, and the score is Jev's `score`. A score of 1.2 whose most likely level is A is the letter A. The two checks are stored as the probabilities the response returns and shown as yes when the probability is at least one half.

The client is constructed without an address. Each call passes `server_url` from `OPENROUTER_ORIGIN`, read once when the app is created, default `https://openrouter.ai`. `timeout_ms` is 10000 and `retries` is a `RetryConfig` with strategy `none`. `finish_run` grades the claims in a thread pool as part of finishing, and returns within 20 seconds.

A claim the agent did not decide is an F with score 0, and the judge is not asked. A claim the judge could not grade is not graded, and it is left out of the average. The judge's cost is the sum of the costs in the responses, stored on the evaluation, apart from `model_cost_per_claim`.

The end-to-end judge stand-in, `e2e/judge_stand_in.ts` on port 8005, answers the decisions call with a fixed grade so the existing finish calls stay off OpenRouter. Playwright sets `OPENROUTER_ORIGIN` to that stand-in. Unit tests stub `backend.judge` and never open a socket to it.

## The improver

`agent/improver.py` builds a `create_agent` on GPT-6 Luna at medium reasoning effort, or on `MODEL_NAME` when that is set. `parallel_tool_calls` is false. `ModelCallLimitMiddleware` stops it at 30 model calls in the round, the same cap as `MAX_MODEL_CALLS` on the claim graph. The checkpointer is its own `PostgresSaver` on the agent's pool, or the in-memory saver in tests.

The system prompt is a goal: improve the claim agent's configuration so the held-out scores meet the objectives, follow the recipe, and never name a claim in a change. It says what the claim agent works from, as the brief describes. The recipe text is inserted under a heading. Rule 14 applies to the prompt around the recipe. The recipe itself stays a list of steps.

The four tools call `agent/improver_api.py` and nothing in `agent/tools.py`. `read_results` returns the lab's report: the current version, its scores on both sets, the wrong queue claims and the five right ones it explained least well, with the handler's decision, payout, reason and reference beside the agent's decision, payout and rationale, the judge's grade, letter and two checks, the earlier rounds, the objectives, the noise, the tolerance, the rule, what is left of the spending limit, and the models allowed. `propose_change` and `propose_recipe` save only after the handler has approved. `run_evaluation` asks the backend for the three runs, then asks it to keep or roll back, and returns the lab's verdict sentence.

Langfuse, when the keys are set, puts the improver's traces for one round in one session named with the round id. A claim worked for one of that round's evaluations is tagged with the round id and the run id.

## The pages

`/configuration` takes the place of `/instructions`, and `/instructions` redirects there. `/improvement` and `/settings` are new. The nav marks the current page.

The Configuration page shows the current version, then every version with its held-out scores and the diff from the one before, with who proposed it, who approved it, the reason and when.

The Improvement page has a page header that says what the page is for. It shows the open round's stage in the words from the table above, refreshing each second without replacing the page. Approve and Reject sit on a waiting proposal. Reject asks for a reason. Start round and Stop round sit with the open round. Under that, the rounds so far, newest first, with the scores before and after, the verdict and the cost. An SVG chart, with no new library, plots the held-out accuracy and grade of each version a round has scored, version 1 included once the opening runs exist. The recipe's versions use the same diff component as the configurations. A handler who cannot run a round sees why, and the buttons are not shown.

The Settings page shows every setting, the models allowed with their efforts and prices, and the appearance: light, dark, or the same as the computer. The choice is stored in the browser. Saving a setting uses the dashboard's own confirm dialog. So do Start round, Stop round, Approve and Reject. The dialog says what will change and asks the handler to confirm.

The Scoreboard gains the average grade beside the measures it already shows. An evaluation's page shows each claim's letter, or not graded, and the two checks as yes or no. Starting an evaluation is unchanged.

The claim page drops the handler dropdown. Sign off records the signed-in handler. A handler who cannot sign off a payout over the limit sees why, and the button is not shown.

Phase 5 brings the queue, the claim, the scoreboard and the new pages to one standard: the same header and spacing, tables with numbers right-aligned and their units, a status shown as a color and a word, loading, empty and error text that says what to do next, and a layout that does not jump when a poll returns. Existing buttons keep their actions.

## Phases

Implementation builds these phases in order. Each phase gets tests, a check against its criteria, a tick here, an update to `docs/STATUS.md`, and a commit. Tests never call a model, the judge or Supabase Auth.

### Phase 1: Sign-in

Handlers sign in before any later page is built. The sign-off, the dispatch and the evaluation start require a token. The claim page uses the signed-in handler.

- [x] `uv add "pyjwt[crypto]"` leaves `pyjwt` in the main dependencies, and `npm install @supabase/supabase-js` at the repo root leaves the dashboard importing it from `dashboard/src/auth.ts` only.
- [x] `data/handlers.json` has `can_approve_over_limit` false for Marcus Oyelaran and Priya Raman, and true for Dana Whitfield. `npm run seed` on SQLite stores those flags and the three emails.
- [x] `POST /api/claims/CLM-1002/sign-off` with no token returns 401. With a token for an unknown email it returns 401. With Marcus's token, after the over-limit approval, it returns 403 and the detail says he can't sign off a payout over the limit. No sign-off row is written.
- [x] The same claim signed off with Dana's token records Dana Whitfield, then the payment records her. `POST /api/dispatches` and `POST /api/evaluations` with no token return 401, and with Dana's token they still reach the agent.
- [x] `POST /api/runs` with no token still creates a run.
- [x] Vitest renders `/sign-in` with email and password and no sign-up link. A mocked session renders the header as Dana Whitfield with Sign out. The claim page shows Sign off for Dana and, for Marcus, the sentence that says he can't sign off a payout over the limit, with no handler dropdown.
- [x] Playwright signs in as Dana through the auth stand-in, the queue shows `CLM-1001`, and Sign out returns to `/sign-in`. A direct visit to `/` while signed out stays on `/sign-in`. The existing specs sign in and still pass.
- [x] `docs/STATUS.md` says how to sign in. `uv run pytest -q` and `npm run check:ts` pass.

### Phase 2: Versions and settings

The configuration and the settings become the backend's records. The claim agent starts reading its version. The Settings page can change the limit, and the next decision uses it.

- [x] After a seed, `GET /api/configurations` returns version 1, instructions equal to `backend/instructions_claim.md`, model `openai/gpt-6-luna`, reasoning effort `low`, and an empty diff. `GET /api/configurations/1` returns those three fields and no score.
- [x] `GET /api/settings` returns the approval limit 1000, the floors 0.6 and 1.0, the lab's noise and tolerance, the spending limit 0.5, 25 agents at once, and the three models with their prices.
- [x] A dispatch and a Scoreboard evaluation each store version 1. `GET /api/evaluations/{run_id}` includes that version.
- [x] With `MODEL_NAME=openrouter/free`, the run stores that model and reasoning effort `default`. The settings' models allowed list is that one model at price 0.
- [x] `PUT /api/settings` with no token returns 401. With Marcus's token it returns 403 and the settings are unchanged. With Dana's token the approval limit becomes 2000, and the change records Dana and the time.
- [x] A claim approved for 1500 while the limit is 1000 waits for sign-off. After the limit becomes 2000, that claim still waits, and a new approval for 1500 on another claim does not.
- [x] `test_the_agent_cant_read_the_scoreboard` passes, and a stubbed claim run uses the instructions returned by `GET /api/configurations/1`.
- [x] Vitest renders the Configuration page with version 1 and the Settings page with the limit `$1,000.00` and the three models. Dana can save. Marcus sees why he can't, and the save button is absent. Choosing dark sets `data-theme="dark"` and survives a reload in the test's storage.
- [x] Playwright, signed in as Dana, opens `/configuration` and `/settings`, changes the limit, and a second browser context signed in as Marcus cannot change it.
- [x] `docs/STATUS.md` says where the configuration and the settings live. `uv run pytest -q` and `npm run check:ts` pass.

### Phase 3: The judge

Finishing an evaluation grades it. The scoreboard shows the grade. The reasons are in the database for the judge and, later, the improver.

- [x] Seeding stores a non-empty `reason` and `reference` on every handler decision in both sets. `GET /api/claims/CLM-1001` does not contain them. The seed's file list is unchanged, and it still does not mention `security`.
- [x] A stubbed judge response with score 1.2 and probabilities highest at A is stored as letter A. Score 2.6 with the highest probability on F is letter F.
- [x] A claim with no decision is letter F and score 0, and the stub judge is not called. A claim the stub cannot grade is not graded. The average of one graded 2 and one ungraded claim is 2.
- [x] The evaluation's `model_cost_per_claim` stays the claim agent's cost. `judge_cost` is the sum of the judge responses and is not added into that figure.
- [x] With `MODEL_NAME` set, finishing an evaluation does not call the judge, and the grade is missing.
- [x] Grading 25 claims whose stub sleeps is still under 20 seconds, and one call uses a 10 second timeout with retries off.
- [x] Vitest shows the average grade on the scoreboard and, on one evaluation, the letter and the two checks as yes or no, beside the handler's decision.
- [x] Playwright's existing finish calls hit the judge stand-in and the scoreboard still shows the fixture's cost of mistakes.
- [x] `docs/STATUS.md` mentions the grade. `uv run pytest -q` and `npm run check:ts` pass.

### Phase 4: The improver and its page

The round, the four tools and the Improvement page. The live model is not called. A stub model plays the improver, and a stub dispatcher plays the evaluations.

- [x] The keep-or-roll-back cases in the table above pass, with the measures worked out by hand.
- [x] A version's held-out scores average the two whole-set round runs and leave out a Scoreboard evaluation and a tiny one on the same version.
- [x] `read_round_results` for a current version includes the queue claims it got wrong and the five right ones with the lowest grades, with the handler's reason beside the agent's rationale and the judge's two checks. The response has no held-out claim id, reason or reference.
- [x] A stubbed `propose_change` saves nothing until `approve_proposal`. A rejection's reason is in the messages the stub model sees on its next call. A proposal whose model is not allowed returns the refusal from the tool, and `GET /api/rounds/{id}` shows no proposal waiting.
- [x] Approving while a dispatch is running returns 409, the detail names the dispatch, and the round still has no decision recorded.
- [x] With $0.20 left and a seen cost per claim of $0.01 on a 25-claim set, `run_evaluation` creates no run and the version is not current. A round whose first claim spends the limit leaves the second claim unstarted, the evaluation `stopped`, and the version rolled back.
- [x] Stopping a round before the verdict leaves version 1 current, and a later `record_round` returns 409. Stopping after a kept verdict leaves the new version current. A round stores the floors from its start, and a settings change after the start does not change its verdict.
- [x] A dispatch and an evaluation record their version. An evaluation inside the round uses the version under test and does not take the lock a second time.
- [x] The claim agent's tools module still has no path to the scores or the handlers' decisions.
- [x] Vitest shows a round moving through the opening evaluations, a change waiting, and finished, with the scores before and after, the verdict and the cost. The diff marks an added line and a removed line. The chart draws a point for version 1 and the tried version. Marcus sees why he cannot start a round.
- [x] Playwright, signed in as Dana, approves a proposal the test has recorded through the API. The auth stand-in is the only sign-in, and the agent stand-in receives the approval.
- [x] `docs/STATUS.md` says how to start a round and that a free model does not run one. `uv run pytest -q` and `npm run check:ts` pass.

### Phase 5: The dashboard and the live runs

The pages share one layout, the docs match the product, and the live checks run once.

The queue, the claim, the scoreboard, the configuration, the improvement and the settings pages use one page header, one spacing scale and one button style. Navigation shows the current page. Tables line numbers up on the right with their units. A status is a color and a word, using the brand's Sea Green, Marigold, Coral, Cerulean and Raspberry. The diff's additions and removals stay readable in both modes, with the darkened or lightened greens from `docs/BRAND.md` rather than bright Sea Green as small text. Loading, empty and error states say what to do next. Polling keeps the current contents until the next response arrives.

`docs/SPEC.md`: the approval limit is a setting, $1,000 to start. The improver may read the handlers' decisions and reasons on the queue set. The claim agent still never sees them, and nothing in the agent reads the held-out set's. The dashboard shows both sets' decisions as it does now. Sign-in replaces the "no sign-in" line. "What the team needs to see" gains the configuration, the grade, the improvement page, the settings and who is signed in.

`docs/TECH_STACK.md`: the configuration and the recipe are versioned records. The judge is `backend/judge.py`. The improver is the sixth part of the agent, `agent/improver.py`, with `agent/improver_api.py` as its client. Sign-in uses the publishable key and the JWKS. Settings live in the database. The appearance lives in the browser.

`docs/PROCESS.md`: a live round is started from the Improvement page, two rounds after one seed, and it is not part of `npm run check`. Students with `MODEL_NAME` set do not run a round.

`docs/CODE_STANDARDS.md`, added as written:

```
7. One client for each caller. The claim agent reaches the backend only through `agent/tools.py`. The improver reaches the backend only through `agent/improver_api.py`. The dashboard reaches Supabase Auth only through `dashboard/src/auth.ts`.

13. The run a claim belongs to is passed on the graph state. It is not a context variable or a global. The improver's round is the thread id on its checkpointer config, not a global.

14. Instructions are a goal and the rules that bind. They are not a numbered list of steps. A recipe stored as data may be a list of steps.
```

`docs/STATUS.md`: the commands, the pages, the sign-in, and what a round costs.

`data/README.md`: `improvement.json`, `models.json`, the handlers' flags, and that seeding copies the reason and the reference for the judge. The agent still must not be shown `data/evals/`.

- [x] Vitest covers the shared header, a right-aligned money cell, and an empty improvement list whose text says to start a round.
- [x] Playwright signs in, changes a setting through the confirm dialog, and switches the theme to light and to dark.
- [x] With `.env` moved out of the way, `npm run check` passes: ruff, pyright, pytest at 80% coverage, ESLint, Prettier, tsc, vitest at 80% coverage, and Playwright.
- [ ] The lab's three users can sign in, sign-up is off, and `HANDLER_PASSWORD` matches. This plan does not create those users or change the OpenRouter credit limit. Not checked: `MODEL_NAME` is set, so the live checks were not run.
- [ ] After one `npm run seed`, with `npm run dev` running and `MODEL_NAME` unset, sign in as Dana Whitfield and run two rounds from the Improvement page. Reject the first proposal with a reason, approve the next one, and approve the rest. Each round's stage shows on the page as it happens. Afterwards the rounds show the scores before and after, the verdict and the cost. The Configuration page shows the versions and their diffs. Not run: `MODEL_NAME` is set.
- [ ] Through Langfuse's API, each round's improver traces are in one session named with that round. Report how far version 1's two held-out runs differed on accuracy, grade, cost per claim and time per claim, beside the seeded noise and tolerance. Not run: `MODEL_NAME` is set.
- [ ] Start a dispatch at N=25 on the current version. Signed in as Marcus Oyelaran, a payout waiting for sign-off cannot be signed off and the settings cannot be changed. Signed in as Dana Whitfield, that payout is signed off and paid. Not run: `MODEL_NAME` is set.
- [ ] Screenshots of the queue, a claim, the scoreboard, an evaluation, the configuration, the improvement page, the settings and the sign-in page, in light and in dark. A fresh subagent reviews them once, as a senior product designer would, against `docs/BRAND.md` and point 8 of `docs/IMPROVE.md`. Fix what it finds and re-check the pages it marked.
- [ ] Report what the live checks spent. On GPT-6 Luna they should come to under $1. Not run: `MODEL_NAME` is set, so nothing was spent.
- [x] `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/CODE_STANDARDS.md`, `docs/STATUS.md` and `data/README.md` match the product. The four earlier plans are unchanged.
