# Runtime plan

SIDENOTE (from the brief): For consistency with the course, please read `labs/week3day4_lab2.ipynb`, which deploys the agent on AgentCore Runtime and points the app at it, without running it. Where the notebook and this document differ, follow this document. The pause in step 1 was in the course's build for self-improvement, before the security build took it out: `git show week2day5-end:agent/harness.py` has its `wait_for_sign_off` node, and `git show week2day5-end:agent/service.py` its `resume_claim` route. Lab 1's `agentcore dev` also serves on port 8080, so stop it before `npm run dev`. Include this sidenote in your plan too.

This plan follows that sidenote. The notebook is read and not run. Nothing here creates or changes an AWS resource. Where the notebook and `docs/RUNTIME.md` differ, the brief wins.

| The notebook | This plan, from the brief |
|---|---|
| It deploys the agent, points the Lambda app at the runtime, runs a dispatch of 25 from the deployed dashboard, reseeds, and tears the AWS resources down | The product learns both routes. The deployment stays in the notebook |
| Its `call_agent` uses `invoke_agent_runtime` with a session id of `lab-` plus a UUID | The app makes the same call, with its own session id, one attempt, and the timeouts below |
| It assumes the entrypoint, the send back, and the app creating runs are already built | This plan builds those |

`docs/PLAN.md` and the later plan files stay as they are. This file is the one we tick off. The four steps are one phase each. Each phase is built, checked, ticked here, written into `docs/STATUS.md`, and committed. The live checks run once, after the fourth phase, on one fresh seed. A phase's automated checks are part of that phase. A check that needs `npm run dev` or a model waits for the live section, so we do not reseed four times.

## Where the brief's notes and this build differ

The notes describe the reference build. This build took another path. Each note's intent is kept.

- The claim graph is `agent/graph.py`, not `agent/harness.py`. Its nodes are `screen`, `agent`, `tools`, `decide`, `record`, `remember`, `sign_off` and `pay`. There is no `agent/api.py`. The claim agent calls the backend through `backend()` in `agent/tools.py`. The improver calls it through `agent/improver_api.py`.
- An approval over the limit already pauses. `sign_off` starts with `interrupt()`, and `graph.resume` continues when that interrupt is waiting and the claim has a sign-off. The service already has `resume_claim`, but it calls `graph.work`, and `work` only resumes a claim whose status is `in_progress`. A sign-off sets the claim to `decided` and pays it, so that route does not finish the graph. `notify_agent` exists and the sign-off route never calls it. `docs/STATUS.md` says the sign-off asks the agent to carry on. The route does not, yet.
- A Gateway refusal does not pause. `pay` records the hold and the graph ends. Phase 1 sends that path into the same pause node. The hold stays in `pay`. The pause node still starts with `interrupt()`, because a resume runs that node from the top.
- An evaluation copy does enter `sign_off`, and `_clear_held_copy` then deletes the thread. The brief wants the copy not to pause. Phase 1 ends a copy's graph without `interrupt()`, and still clears the thread, so the copy is handled as it is today.
- `remember` runs before `sign_off`, so an over-limit claim would be saved to memory while it is still waiting. The brief's resume test saves on the way out. Phase 1 skips `remember` on the way into the pause and runs it after a sign-off resume. A normal approval under the limit still remembers and then pays, which is the path the current tests cover. The agent never pays over the limit.
- The decisions table has one row per claim. A send back has to keep that decision and clear it, and a claim can be sent back more than once. Phase 2 adds a table of returned decisions rather than a second current row.
- Instructions are `backend/instructions_claim.md`. The file does not say a decision can't be changed afterwards. The sentence that changes is the one that says the system picks the claim up once a handler signs off. The note's treatment stays in the graph's message, in code, so a new instructions version cannot drop it.
- The service is FastAPI on port 8002. It answers `{"status": "accepted"}` with 202, and `GET /health` answers `{"status": "ok"}`. The client in `backend/agent_service.py` uses a 5-second timeout. The brief's client uses 10 seconds on the laptop and posts to `/invocations`. The dispatch body field is `n`, not `agents`.
- One run at a time is a flag in the service process. The service creates the run or the round, and on startup it marks every running run stopped. Phase 3 keeps that refusal, as an answer of `{"refused": ...}`. Phase 4 moves the check, the create, and the review onto the app, and takes the startup sweep back out.
- The checkpoint pool already sets `prepare_threshold` to `0`. Phase 3 sets it to `None`, which is what works through the transaction pooler.
- `runtime/` and `agentcore/` are still under `setup/setup_week3day4/`. Lab 1 moves them to the repo root, which is where the brief expects them. Phase 3 copies those two folders to the root if they are not there, and does not edit them. `runtime/main.py` already imports `app` from `agent.entrypoint` and runs it. The CDK stack stages `runtime/` and `agent/` and installs the `runtime` group from `uv export`. Nothing in those files has to change for the agent to run.
- The sign-off control is `ClaimActions` in `dashboard/src/ClaimPage.tsx`. There is no `SignOffForm.tsx`. The end-to-end test "a sign-off pays the claim without calling the agent" has to change, because a sign-off now does call the agent.
- `boto3` is already a project dependency and is not in the `server` group. `bedrock-agentcore` is not a dependency yet.

## How a paused claim moves

| From | What happens | To |
|---|---|---|
| In progress | Approve over the limit, or the Gateway refuses the payment | Waiting for sign-off, graph paused |
| Waiting for sign-off | A senior handler signs off | Decided and paid. The agent resumes, ends, and saves to memory when memory is on |
| Waiting for sign-off | A senior handler sends it back with a note | Sent back, current decision cleared, the old decision kept |
| Sent back | The resume, or a dispatch, takes it | In progress, and the graph continues with the note |
| In progress, after a send back | A new approval over the limit | Waiting for sign-off again |
| In progress, after a send back | A new decision within the limit, or a decline or a referral | Decided |

A claim is paused when its thread has an interrupt waiting. `next` naming `sign_off` before that interrupt has run is not enough. A resume runs beside a dispatch or an evaluation and does not take the one-at-a-time lock. The payment of an over-limit approval stays the app's.

## Phase 1: The claim approval comes back

The over-limit pause stays the `sign_off` node. Two paths reach it, and neither remembers first.

- `record` sees a waiting-for-sign-off status. If the claim is not an evaluation copy, the graph goes to `sign_off` and does not run `remember`. A copy ends. Its decision stays, it still counts as handled, and `_clear_held_copy` still deletes the thread.
- `pay` still records a Gateway hold. The edge then goes to `sign_off` instead of ending.

`sign_off` starts with `interrupt()`. On a resume whose answer is a sign-off, it records the activity it records today, runs `remember`, and ends. It does not call `pay`. The sign-off answer is still the handler and the time from the claim. Phase 2 adds the other answer, the note, in this same node.

`resume_claim` reads the claim and resumes only a paused thread. It answers at once that it has taken the claim, and the work runs on a background thread, outside any run, on the current version's claim graph. A claim that is not paused is refused with the reason. The sign-off route, after its transaction has committed, asks the agent to resume. The response is the updated claim either way. A failed or timed-out call logs a warning, and the sign-off and the payment stand. If the agent never resumes, the claim is not saved to memory. `docs/STATUS.md` lists that gap.

The service is still FastAPI in this phase. The route stays `POST /claims/{claim_id}/resume`. Phase 3 changes the transport, not this behavior.

Tests use stand-ins. They do not call a model, AWS, Supabase Auth, or the Gateway.

- [x] An approval over the limit pauses with an interrupt on the claim's thread, the claim is waiting for sign-off, and it is not saved to the stand-in memory before the pause. A run still counts it as handled.
- [x] A payment the Gateway refused pauses the same way, with the hold recorded and the interrupt waiting.
- [x] An evaluation copy over the limit does not pause. Its decision is kept, it counts as finished, and its thread is cleared.
- [x] A resume after a sign-off ends the graph, does not pay again, and saves the claim to a stand-in memory. A security-check referral and a copy still save nothing.
- [x] `resume_claim` refuses a claim that is not paused, with the reason, and a paused claim is accepted and worked off the request thread. A resume does not wait for a dispatch that is already going.
- [x] The sign-off route pays and returns the claim when the agent accepts, and when the call fails or times out. The failure is logged. The payment remains.
- [x] The end-to-end sign-off pays the claim and the stand-in records the resume call.
- [x] `uv run pytest -q` passes.

## Phase 2: Sign off or send back

A handler who can sign off, on a claim waiting for sign-off that is not a copy, sees Sign off and Send back. The note is required and at most 1,000 characters. The queue gains the status Sent back, in the same pills as the other statuses. The words stay plain, in US spelling, with the brand colors already in use.

`send_back_claim` is `POST /api/claims/{claim_id}/send-back` with body `{note}`. The handler comes from the session, through the same check as the sign-off. A handler who cannot sign off gets the sign-off's 403. A blank note, or a note over 1,000 characters, is 422. An evaluation copy, or a claim that is not waiting for sign-off, is 409.

The write is one transaction. It updates the claim only while the status is waiting for sign-off, and it checks the row count, the way `finish_run` does. The sign-off uses the same condition on the way to decided. Two requests at once cannot both succeed: one gets the claim, the other gets 409. The send back copies the current decision into a new returned-decisions table, with the note, who sent it back, and when, then deletes the current decision row. It appends the note as a step. The claim's status becomes `sent_back`. The route then asks the agent to resume, and returns the claim either way. A failed or timed-out call logs a warning and leaves the claim sent back.

`take_claim` is `POST /api/claims/{claim_id}/take`. Only the agent's key can call it. It moves a claim from sent back to in progress with a conditional update, and only the first caller gets a row. The second gets 409. The resume calls it for a sent-back claim and refuses, with the reason, when it cannot take the claim. A dispatch's worker calls it too.

While a resume works, it tells the app the claim is still in hand. The app stores that time on the claim. A dispatch's claim list includes waiting claims and sent-back claims, and it leaves out an in-progress claim whose resume was heard from in the last five minutes. Tests set that timestamp. They do not wait five minutes. The same report is what phase 4 uses for a run and a round. In this phase only a claim is reported.

Whoever holds the claim resumes the paused thread with the note from the returned decision. The message to the model is built in the graph, not read from the instructions. It names who sent the decision back, and it says the note is a senior handler's review, to be checked against the policy wording and the claims manual like everything else, and that the claim is referred to a handler, with the reason, when the wording does not support what the note asks. After `interrupt()` returns that answer, the node clears the graph's decision and sets `model_calls` back to 0, so the old payout cannot be paid and the claim has its 30 calls again. The graph then goes back to `agent` and works until it records a new decision. That decision uses the checks it uses today: an approval needs its calculation, a payout over the limit pauses again, and one within the limit is paid. A claim can be sent back more than once.

A send back the agent never accepted stays `sent_back`. The next dispatch takes it and, because the thread is still paused, resumes it with the note rather than starting a fresh attempt. The claim page says the claim is waiting for the next dispatch while the status is sent back.

The claim payload includes each returned decision, with its note, who sent it back, and when, beside the current decision. The agent's API document stays the six operations. Send back and take are not on it.

`backend/instructions_claim.md` changes only the sentence that says the system picks the claim up once a handler signs off, so a handler may also send the decision back with a note. The rest of the file stays.

`docs/SPEC.md` gains the sent-back status, the send back, and the rule that a dispatch also takes claims that were sent back.

- [x] A blank note and a note over 1,000 characters are 422. An evaluation copy, a claim that is not waiting for sign-off, and a handler who cannot sign off are refused as the sign-off refuses them. The sign-off's refusal of a copy is unchanged.
- [x] A sign-off and a send back at the same moment: one succeeds, the other is 409, and the claim is either paid or sent back, not both.
- [x] A send back keeps the decision with its note, who sent it back, and when, clears the current decision, records the note as a step, and sets the status to sent back. The response is that claim when the agent accepts and when the call fails.
- [x] A resume and a dispatch both calling `take_claim`: one gets the claim, the other is refused. A dispatch whose list is built during a resume with a fresh report leaves that claim out.
- [x] A resume with the note clears the graph's decision, resets the model-call count, gives the model the handler's message, and can record a new decision. One new approval under the limit is paid. One over the limit waits for sign-off again and pauses. A second send back keeps both returned decisions.
- [x] A send back whose call to the agent fails stays sent back, and the next dispatch takes it and resumes the paused thread with the note.
- [x] The queue lists sent-back claims as Sent back. The claim page shows each returned decision with its note, who sent it back, and when, beside the current decision, the note among the steps, and, while the claim is sent back, that it is waiting for the next dispatch.
- [x] `uv run pytest -q` passes, and the dashboard unit tests pass.

## Phase 3: The agent as an AgentCore app

If `runtime/` and `agentcore/` are not at the repo root, copy them unchanged from `setup/setup_week3day4/`. Do not edit them.

`agent/entrypoint.py` replaces `agent/service.py`. It builds `app = BedrockAgentCoreApp()` with one entrypoint. Importing it opens nothing: no pool, no client, no credential fetch. The first request gets the process ready, once. If that fails, the request answers with the error and the next request tries again. Getting ready checks the agent's key is set, opens the checkpoint pool, and marks leftover runs and rounds stopped. Phase 4 removes that sweep. On Runtime, which the agent recognizes because `AGENTCORE_CREDENTIAL_<NAME>_NAME` is set, getting ready also reseeds Python's random numbers and fetches each credential into the setting `<NAME>`. The fetch uses `requires_api_key`, applied while getting ready, during the request, not at import and not on a thread of its own. A health check gets ready like any other request.

Off Runtime, a request without `Authorization: Bearer <the agent's key>` is 401, except the health check. On Runtime the agent does not ask for a key. The app sends the key only on the laptop route.

Each payload names an operation and carries the inputs that operation takes today. The field on a dispatch is `n`.

| Payload | What it does |
|---|---|
| `{"operation": "health"}` | Answers `{"healthy": true}` |
| `{"operation": "run_claim", "claim_id": ...}` | Works one claim |
| `{"operation": "resume_claim", "claim_id": ...}` | Resumes one paused claim |
| `{"operation": "start_dispatch", "n": 25}` | Accepts a dispatch |
| `{"operation": "start_evaluation", "n": ..., "set_name": ..., "scope": ...}` | Accepts an evaluation |
| `{"operation": "start_round", "handler_id": ...}` | Accepts a round |
| `{"operation": "approve_proposal", "round_id": ..., "handler_id": ...}` | Accepts an approval |
| `{"operation": "reject_proposal", "round_id": ..., "handler_id": ..., "reason": ...}` | Accepts a rejection |
| `{"operation": "stop_round", "round_id": ...}` | Lets go of a round |

An acceptance is `{"accepted": true}`. A refusal that is a 409 today, such as a second dispatch while one is running, is `{"refused": "<the reason>"}`. An unknown operation, or an input missing or wrong, is a 400 that says what is wrong. The entrypoint checks what it must, registers the work with `add_async_task`, answers, and does the work on a thread of its own. It completes the task when the work ends, including when the work fails. `/ping` says `HealthyBusy` while a task is registered and `Healthy` when the work has finished or failed.

`npm run dev` serves `agent.entrypoint:app` with uvicorn on `127.0.0.1:8080`, with reload, in place of the service on 8002. `UNDERCOVER_AGENT` defaults to `http://127.0.0.1:8080`. The app posts the payload to `/invocations` with the bearer key and a 10-second timeout. Every call still goes through `backend/agent_service.py`.

When `UNDERCOVER_AGENT_RUNTIME` is set, the app sends the same payload with `invoke_agent_runtime`, in the region the app runs in, and reads the same JSON. Each request starts a new session, with an id of its own at least 33 characters long. The client makes one attempt, waits up to 5 seconds to connect and 20 to read, and sends no key.

The agent did not take the work when the request was never sent or never connected, when the answer is an error, or when the body is a refusal. Anything else that goes wrong after the request was sent, such as a timeout or an answer cut off, may have started the work, so the caller changes nothing. A refusal reaches the handler as a 409, with the reason. A timeout tells the handler to reload the page to see whether it went through. The sign-off and the send back still return the claim either way.

The checkpoint pool uses `prepare_threshold=None`.

`bedrock-agentcore` joins the project dependencies. `pyproject.toml` gains a `runtime` group with exactly the packages `import runtime.main` needs, including `bedrock-agentcore`, at the versions `uv.lock` already pins. `boto3` joins the `server` group. Ruff and pyright include `runtime/`. `npm run check` imports `runtime.main` with only the runtime group, from a temporary directory, the way it imports `backend.main` and `context.server`. Pytest and the end-to-end backend blank `UNDERCOVER_AGENT_RUNTIME`, so no test calls AWS.

The end-to-end stand-in moves to `/invocations` and `/ping`. Playwright waits on `/ping`. It still only records the call and accepts it. Phase 4 teaches it to finish a run.

`docs/TECH_STACK.md` describes the AgentCore app, the two routes, the port, and the deployment: one runtime `agent` from `agentcore/`, packaged as `runtime/` with `agent/` beside it, without the tests, the runtime group's packages for Linux on ARM and Python 3.12, and `runtime/main.py` as what Runtime starts. The runtime's role may call the Gateway and use the Memory. On Runtime, `OPENROUTER_API_KEY`, `UNDERCOVER_API_KEY` and `DATABASE_URL` (the transaction pooler, port 6543) are credentials the agent fetches on its first request. `UNDERCOVER_API`, `UNDERCOVER_GATEWAY_URL` and `UNDERCOVER_MEMORY_ID` come from `agentcore/.env.local` at deploy. On Runtime the tools always go through the Gateway, and the runtime's role signs those requests. The app's `UNDERCOVER_AGENT_RUNTIME` is the runtime's ARN, which the app's role may invoke. `docs/PROCESS.md` and `docs/CODE_STANDARDS.md` name the entrypoint, the port, and the new check. The standard stays one client: the backend reaches the agent only through `backend/agent_service.py`.

- [x] Importing the entrypoint opens no pool and fetches no credential. On Runtime, with a stand-in for Identity, the first request fetches each credential into its setting once, and a second request in that process does not fetch again. A failed ready is answered as an error, and the next request tries again.
- [x] Through Starlette's `TestClient`: each operation accepts and refuses, a payload with an input missing is 400 and says what is wrong, `/ping` is busy while work is going and healthy once it has finished or failed, a request without the key is 401 off Runtime and accepted on Runtime, and the health check without the key answers `{"healthy": true}` once ready.
- [x] The app's laptop route sends the bearer key, the payload, and a 10-second timeout, and passes on an acceptance and a refusal. A connection that never opens, and an error answer, count as not taken. A timeout or a cut-off answer changes nothing. The Runtime route does the same with a session id at least 33 characters long, one attempt, and no key.
- [x] The pool is built with `prepare_threshold` of `None`.
- [x] `npm run check` includes the runtime-group import, and that import passes. Ruff and pyright cover `runtime/`.
- [x] The end-to-end tests pass against `/invocations` and `/ping`.
- [x] `uv run pytest -q` passes.

## Phase 4: The app keeps one run at a time

The app, not the agent, keeps one piece of work going: a dispatch, an evaluation, or a round that is open and has no proposal waiting for review. A round that is waiting for a handler's review does not count. A resume does not count. A handler who starts another piece while one is going gets a 409 that names what is going. The queue, the scoreboard, and the improvement page already show that refusal.

The check and the write share one short transaction, committed before the app asks the agent. A request uses one database connection at a time. The lock is one row, updated with a condition and checked by the row count, so two requests at once cannot both pass. SQLite begins a transaction at its first write, so that update is the first write. The row remembers what it holds and when the app last heard, which is the later of the start and the agent's last report.

The app then asks the agent with three operations, in place of the ones that create a run, create a round, or record a review:

| Payload | When |
|---|---|
| `{"operation": "work_run", "run_id": ...}` | After the app has created a dispatch or an evaluation |
| `{"operation": "work_round", "round_id": ...}` | After the app has created a round |
| `{"operation": "carry_round_on", "round_id": ...}` | After the app has recorded the review |

This build has no separate proposal id. A round holds one proposal, and the review is already on the round as who decided, what they decided, and the reason. `carry_round_on` takes the round id, and the agent reads the review from the app. It no longer posts the review. `run_claim`, `resume_claim`, `health`, and `stop_round` stay. The agent still creates the evaluation runs a round makes as it goes. It no longer creates the dispatch, the handler's evaluation, or the round.

When the agent did not take the work, the app undoes its write: a run is marked stopped with the reason, a new round is stopped, and a review is cleared so the proposal waits again. The handler gets the answer they get today. A timeout or a cut-off answer leaves the work going.

The agent no longer marks every run and round stopped when it gets ready, and it no longer keeps one piece of work in its own process. Two Runtime sessions can be alive. Only the app's check keeps one piece going. When work on a run or a round fails, the agent stops that run or that round by its id. Stopping a round stops its running evaluation. The agent refuses `work_run` when the run is not running, and `work_round` or `carry_round_on` when the round is not open.

While the agent works a run, a round, or a resumed claim, it reports to the app every minute. A round's report covers the evaluation it is working on. Work the app has not heard about for five minutes counts as stopped, from the later of the start and the last report. The next time a handler asks to start work, the app marks that work stopped with the reason "The agent stopped answering", and a stale round takes its running evaluation with it. The app does not mark an evaluation stopped on its own. The new work then goes ahead. Runs and rounds gain a stop reason, and the dashboard shows it when they are stopped.

The end-to-end stand-in is given the app's address and the agent's key. When it is asked to work a run, it finishes that run through the app, so the next start is not stuck behind a run the stand-in will never finish. The existing end-to-end tests expect the app to create the run and to post `work_run`.

`docs/SPEC.md` says the app keeps one dispatch, evaluation, or working round at a time, and that a resume runs beside it. `docs/TECH_STACK.md` says the app creates the run, the round, and the review, and then asks the agent to work them. `docs/STATUS.md` matches.

- [ ] A second start is 409, naming what is going, while a dispatch, an evaluation, or a working round is in progress. A round that is waiting for review does not block a start. A resume is accepted beside a dispatch.
- [ ] Two starts at the same moment: one is accepted, the other is 409, and only one run or round was created.
- [ ] A start after work has been quiet for five minutes marks that work stopped with "The agent stopped answering", stops a quiet round's evaluation with the round, and the new work goes ahead. An evaluation is not marked stopped on its own.
- [ ] A start the agent refuses or never connects to is undone: the run is stopped with the reason, a new round is stopped, or the review is cleared. A timeout leaves the work going. The handler's refusal and timeout answers are the ones they get today.
- [ ] The agent refuses a run that is not running and a round that is not open. A failed run stops only itself. A failed round stops that round and its running evaluation, and no other run.
- [ ] Getting ready no longer marks other runs or rounds stopped. The agent no longer refuses a second piece of work on its own.
- [ ] `carry_round_on` reads the review from the round and does not post one. The improver still creates the evaluations inside a round.
- [ ] The dashboard shows a run's or a round's reason for stopping.
- [ ] The end-to-end tests pass with the app creating the run, the round, and the review, and the stand-in finishing the run it is given.
- [ ] `uv run pytest -q` passes.

## Live checks

One `npm run seed`, then `npm run dev`, on the default model, on the direct route, with memory off. `UNDERCOVER_AGENT_RUNTIME` is unset. Stop Lab 1's `agentcore dev` first if it is still on port 8080.

- [ ] A dispatch at N=25 works the queue. Starting another while it runs is refused on the dashboard, and the refusal names the dispatch.
- [ ] Signed in as Dana Whitfield, one claim over the limit is sent back with a note and decided again. The claim page shows both decisions and the note. Another claim over the limit is signed off, paid, and the agent's work on it ends.
- [ ] An evaluation of the evaluation set's five tiny claims finishes, and its copies do not pause.
- [ ] The claim pages above are checked in the browser. The report says what the dispatch and the evaluation spent.
- [ ] With `npm run dev` stopped, `uv run --env-file .env --isolated --only-group runtime python -m runtime.main` serves the agent on port 8080, and `{"operation": "health"}` posted to `/invocations` answers `{"healthy": true}`.
- [ ] `npm run check` is green with `.env` moved out of the way.

## Not in this plan

- A Runtime session for each claim.
- Langfuse on Runtime.
- Stopping a Runtime session from the dashboard.
- Creating or changing anything on AWS.
- Editing `runtime/` or `agentcore/` after they are at the root.
