# Review of `docs/PLAN_COPILOT.md`

## Overall assessment

The plan is strong on scope, phasing and traceability to `docs/COPILOT.md`. It keeps the hand-written LangGraph requirement, separates the Copilot from the claim agent, uses handler sign-in instead of the agent key, includes the confirmation interrupt, covers direct and Gateway context routes, adds the second AgentCore runtime, and leaves AWS resource creation to the notebook.

It is not ready to implement unchanged. Several contracts are incomplete or conflict with the current code. The most serious gaps are durable chat history, stale-turn concurrency, authentication on a resumed confirmation, preventing evaluation answer-key leakage, the lifecycle of step cards, and the Copilot runtime's Memory policy. These should be corrected in the plan before implementation.

## Blocking issues

### 1. The proposed records cannot preserve or render a multi-turn conversation

The Phase 1 conversation record has one `answer` field and no message or turn table. The API accepts later messages, but the plan does not say where each handler message and each Copilot answer is stored. LangGraph checkpoints may retain model messages, but the sidebar reads conversations from the app and there is no app API for reading checkpoint state.

This would lose the transcript needed to:

- reopen an earlier conversation;
- render multiple handler and Copilot messages in order;
- retain failed and stopped turns alongside later successful turns;
- title a conversation from its first question without conflating that question with the current turn;
- prove that only the current message and answer were sent to Memory.

Revise the records to separate:

- conversations: owner, title and creation time;
- turns: a unique `turn_id`, status, timing, usage, answer and confirmation;
- messages: ordered handler and Copilot messages associated with a turn;
- steps: ordered tool activity associated with a turn.

Store the handler message before invoking the Copilot and store the final answer when the turn completes. `GET /api/conversations/{id}` should return the ordered transcript, current turn and confirmation.

### 2. A stale background turn can overwrite a later turn

The brief allows a handler to continue after a turn has been working for 20 minutes, even though the old worker may still be running partway through a step. The plan tracks state only by `conversation_id`. If the handler starts another turn, the old worker can later post a step, pause, failure or answer and overwrite the new turn.

Every turn needs a unique `turn_id` or generation. All step, pause, finish and failure writes must include it. The app should accept a write only when that turn is still the conversation's current turn. A stale worker's writes should be rejected without changing the new turn.

The one-turn-at-a-time transition also needs an atomic conditional update. Two simultaneous messages must not both see an idle conversation and start two turns. Add tests for:

- two messages submitted at the same time;
- a stopped old turn finishing after a new turn starts;
- a stopped old turn attempting to pause after a new turn starts.

### 3. Runtime token transport and confirmation reauthentication are incomplete

The brief requires the handler's sign-in to travel from dashboard to app to Copilot on every message and every confirmation answer. On the laptop it can be an `Authorization` header. `invoke_agent_runtime` cannot preserve that inbound HTTP header automatically, so the Runtime payload must carry the token. The proposed `turn` and `resume` payloads do not include it.

The token should be passed as an ephemeral payload field, moved immediately into LangGraph context, and never copied into graph state, config, steps, messages, Memory or application logs. The plan should explicitly prohibit logging the payload.

There is a second problem on resume: LangGraph resumes at the interrupted `confirm` node, not at `START`, so the `identify` node does not run again. The current plan therefore does not meet “each answer to a confirmation starts by asking our app who is signed in.”

Make the `confirm` node begin by calling `/api/me` on every execution, including the resumed execution, using the fresh token in the new context. Recheck both ownership/identity and sign-off permission before acting.

Add tests that:

- Runtime receives the renewed token in the resume payload;
- a resumed graph calls `/api/me` before signing off;
- an expired, changed or rejected sign-in causes no sign-off and no model call;
- the token is absent from serialized checkpoints and captured logs.

### 4. Existing evaluation reads expose the held-out answer key

The plan says `get_evaluation` omits handlers' labelled decisions, but the current `backend.runs.get_evaluation` response includes each claim's `handler_outcome` and `handler_payout`. A handler may see that on the Scoreboard, but the Copilot must not.

The plan does not define how the same existing route gives the dashboard the comparison while withholding it from the Copilot. Calling it with the same handler token and merely documenting an omission is insufficient.

Add a dedicated sanitized read for the Copilot, or make the Copilot tool call a backend operation that returns only the run metadata and aggregate measures it is allowed to see. Do not send per-claim handler decisions to the model or store them in step details. `pilot_criteria` should consume a code-produced aggregate payload containing only the needed measures.

Tests should assert recursively that Copilot tool results and recorded steps contain no handler outcome, handler payout, handler reason or held-out claim answer.

### 5. The confirmation control flow is not implementable as described

`request_sign_off` is listed as a model tool run by `ToolNode`, but the graph says the `agent` node routes directly to `confirm`. A model tool call normally routes `agent → tools`; the plan does not define how the tool changes graph state or routes to `confirm`.

Specify one concrete mechanism, such as a tool returning a LangGraph `Command` that updates typed state and goes to `confirm`, or a conditional edge after `ToolNode` based on a typed pending-confirmation field.

Also define:

- how the original `tool_call_id` is retained;
- how Cancel or successful sign-off becomes a `ToolMessage` before returning to the model;
- how the pause is written to the app before the async task completes;
- how only the first confirmation answer atomically changes `waiting_for_confirmation` to `working`;
- what happens if invoking the resume fails;
- how a duplicate click is refused without a second Runtime invocation.

Add tests for duplicate confirmation requests and an app/Copilot failure after the answer is accepted.

### 6. The step schema cannot support the required cards

The proposed step API only appends `{message, kind, detail}`. The sidebar must show one card moving through `working`, `done`, `refused` or `failed`, with elapsed time while running, final duration, input, trimmed output and failure reason.

Define a stable `step_id` and fields for:

- `turn_id`, sequence and tool name;
- category and whether it changes records;
- sanitized input;
- state;
- `started_at` and `finished_at`;
- sanitized/trimmed result or error;
- context file, system, owner and review date where applicable.

Provide an atomic start/update contract, not unrelated appended lines. Record the working step before the call and update it after the call. A 15-minute polling tool must therefore appear as working during the wait.

Tests should observe the intermediate working state, not only the final card.

### 7. Returning the run id requires a real change to the claim-agent entrypoint

Today `POST /api/dispatches` calls the claim agent, which accepts a background task; `_run` creates the run inside that task after the response. The backend therefore cannot return the new `run_id`.

The plan correctly needs the run id, but it understates the required change while also saying the claim agent stays unchanged. State explicitly that `agent/entrypoint.py` will acquire the existing work lock, create the dispatch/evaluation synchronously, return its id, then register background dispatch of that existing run. `_run` must stop creating a second run.

Define failure behavior:

- a refusal creates no run;
- failure to register the async task marks the created run stopped;
- an exception in background work marks that exact run stopped;
- both dispatch and evaluation return their own id;
- the dashboard can ignore the added response field.

The current plan tests only the dispatch response. Add equivalent evaluation tests.

`wait_for_run` also lacks a specified handler-readable route. `GET /api/dispatches/current` is not an id-addressed read. Add a sanitized `GET /api/runs/{run_id}` or explicitly define separate dispatch/evaluation polling paths and verify the returned id on each poll.

### 8. The deployment policy does not permit the Copilot Memory

`runtime/policy.json` currently grants Memory access only to:

`arn:aws:bedrock-agentcore:*:*:memory/undercover_memory-*`

That does not match `undercover_copilot_memory-*`. The plan changes environment settings but does not include the required policy change.

Prefer a separate Copilot policy file referenced only by the `copilot` runtime. It should allow the Gateway and `undercover_copilot_memory-*`; the claim runtime should retain access only to `undercover_memory-*`. This preserves the intended separation instead of granting both runtimes both Memories.

Add a static test or success criterion that inspects both runtime definitions and policy resource patterns.

## Important issues and implementation risks

### 9. The Copilot instructions route is missing

The plan says `backend/instructions_copilot.md` is loaded through the app, but the API table has no Copilot-instructions route. `/api/instructions` currently serves claim-agent instructions.

Add a handler-authenticated Copilot instructions operation, or explicitly include the instructions in `/api/me`. A dedicated read is clearer. Test that the graph receives that exact text and that it is not the claim-agent configuration.

### 10. Conversation status is internally inconsistent

The proposed stored statuses are `working`, `waiting_for_confirmation`, `done` and `failed`, but the state table and tests expect `stopped`. Define whether `stopped` is persisted or derived. Persisting it when stale work is detected is clearer and supports conditional writes from issue 2.

Specify whether `started_at` is the conversation creation time or turn start time. Each turn needs its own start, resume, finish and active-working duration. Clarify whether the displayed duration excludes time waiting for confirmation; otherwise a next-day confirmation will show a misleading multi-day turn time.

### 11. Handler-only routing and the API-key precedence need explicit work

The current `guard_request` defaults unknown API routes to agent-only access. Every new Copilot route must be classified correctly. More importantly, current handler routes do not automatically reject a request that also carries a valid `X-API-Key`; `require_handler` ignores that header.

The brief says a request carrying the key is treated as the agent's whatever else it carries. Add a shared `require_copilot_handler`/equivalent rule that rejects `X-API-Key`, validates the bearer token and checks conversation ownership. Use it consistently for reads, messages, steps, pauses and turn completion.

Test more than `/api/me`: cover a conversation read, a write and a sign-off request carrying both credentials.

### 12. “What needs me” is too narrowly scoped

The plan adds sent-back claims “in this run” to the latest dispatch summary. The brief asks for any sent-back claim the agent has not worked yet. A dispatch cap can leave a sent-back queue claim outside the run.

Compute the “needs a handler” result in code from the completed run plus the current queue, so it includes:

- held payouts from that run;
- referred and left-for-handler claims from that run;
- all currently sent-back queue claims not yet retaken.

Return one structured payload to the model so it does not infer or count these categories.

### 13. The Supabase refresh design is not specified

`dashboard/src/auth.ts` currently stores no expiry and has no refresh operation. “Refresh when under 20 minutes” needs a concrete contract:

- retain `expires_at` in the session;
- before a Copilot message or confirmation, call Supabase `refreshSession` when the remaining lifetime is below 20 minutes;
- publish the renewed token before constructing the request;
- if refresh fails, do not send the message/answer and show sign-in is required.

Tests should cover both “still fresh” and “refresh required,” plus a failed refresh.

### 14. Gateway tool naming conflicts with the brief's explicit note

The plan says a card shows `lookup_term`, not `undercover-context___lookup_term`. The brief explicitly notes that Gateway tools are named after their target and that a card shows the tool's own name. The safest reading is that a Gateway card should show its published name.

Clarify expected behavior and test both routes:

- direct: `lookup_term`;
- Gateway: `undercover-context___lookup_term`.

### 15. Memory namespaces and failure behavior need stronger criteria

The plan checks handler isolation but not the required namespaces. Add assertions for:

- `/handlers/{handler_id}/preferences/`;
- `/handlers/{handler_id}/facts/`;
- conversation id used as the Memory session;
- only the handler message and final answer written as events.

As with claim memory, a Memory lookup/save outage should be logged without losing an otherwise valid Copilot answer. The token and tool data must not appear in the log.

### 16. Markdown rendering needs a safe, testable design

The dashboard currently has no Markdown renderer. The plan should name the dependency or a deliberately small renderer, support GitHub-style tables, and disable raw HTML. Claim-id link conversion must work in paragraphs, lists and table cells without turning arbitrary text into unsafe links.

Add tests for escaped HTML, links, lists and a small success-criteria table.

### 17. Usage, cost and call-limit behavior are underspecified

Define how every model response contributes prompt tokens, completion tokens and OpenRouter cost, including responses before and after a confirmation. Specify what happens on the 25th call: the turn should fail or finish with a clear message, not silently loop or produce no answer.

The final app write should be authoritative for `model_calls`, cost and active processing time. A failure catcher around graph invocation must mark the exact turn failed and complete the AgentCore async task.

### 18. Some acceptance criteria should test the actual persistence boundary

The strongest criteria are present, but add explicit restart tests for:

- a completed multi-turn transcript after rebuilding the Copilot graph;
- a pending confirmation after rebuilding the graph and app-side store;
- resuming with a fresh Copilot instance and the same Postgres saver;
- a different handler being unable to list, read, message or resume the conversation;
- a stale prior turn being unable to mutate the conversation.

An in-memory saver cannot prove restart durability. Use a saver stand-in that is reopened over the same persisted state, or an isolated Postgres test where the project already supports one. The live Supabase check remains the final proof.

## Minor corrections

- Phase 1 says the agent's start operations create runs before answering, but the current code does not. Describe this as planned work, not current behavior.
- The sentence that “laptop SQLite tests and Supabase share one pool of 4” is inaccurate. Without `DATABASE_URL`, the graph uses `InMemorySaver`; with it, `PostgresSaver` uses a process-local pool of up to four connections.
- Name the required new TypeScript types and API response shapes, especially transcript, turn, step and confirmation payloads.
- Add input limits for messages, customer-name searches and step details. Trimming only in the UI still allows unbounded database rows.
- Define failure/refusal status codes consistently: 401 for invalid sign-in, 403 for insufficient permission, 404 for another handler's conversation, 409 for state conflicts.
- Phase 5 should also assert that `docs/STATUS.md` is updated; it is mentioned in prose but omitted from that criterion.

## What the plan does well

- It follows the requested six-phase process and leaves live model checks until one final seed.
- It correctly keeps AWS creation out of implementation.
- It uses a hand-written `StateGraph`, `ToolNode`, `PostgresSaver`, `interrupt()` and `Command(resume=...)`.
- It separates the Copilot client from the claim-agent and improver clients.
- It recognizes that the handler token belongs in graph context, not checkpoint config.
- It includes direct and Gateway context routes, optional Memory, Runtime V2, a second runtime and laptop port 8081.
- It makes success-criteria figures code-produced rather than model-calculated.
- It covers the key user experience: responsive sidebar, intermediate tool cards, confirmation, conversation list, dark mode and existing-page compatibility.
- It includes stub-model, stand-in, end-to-end and live checks without calling AWS or models in `npm run check`.

## Required plan revisions before implementation

1. Add durable transcript, turn and step records with unique ids.
2. Make all background writes conditional on the current `turn_id`.
3. Define token transport for Runtime and reauthenticate at the top of resumed confirmation.
4. Add a sanitized evaluation/run read that cannot expose the answer key.
5. Specify the exact ToolNode-to-confirmation routing and idempotent resume flow.
6. Redesign step persistence for working/done/refused/failed updates.
7. Describe and test the claim-entrypoint change that returns run ids.
8. Add a Copilot-specific Runtime Memory policy.
9. Add the missing Copilot-instructions read and consistent handler-only auth.
10. Expand acceptance criteria for concurrency, duplicate confirmation, restart durability, exact Memory namespaces, token refresh and stale-worker rejection.

After these revisions, the six-phase structure is suitable for implementation.
