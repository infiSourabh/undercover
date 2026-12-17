# Copilot plan

SIDENOTE (from the brief): For consistency with the course, please build the Copilot the way the course has built its agents. Its agent loop is a LangGraph `StateGraph` written by hand: a node that calls the model, LangGraph's `ToolNode`, and the loop between them, with a `PostgresSaver` checkpointer, as in `labs/week2day3.ipynb` and the claim agent's graph. Please don't use LangChain's `create_agent` for it. The pause before a sign-off is an `interrupt()` in a node of its own, resumed with `Command(resume=...)`, since LangGraph runs an interrupted node again from the top when it resumes, as the claim agent's wait for a handler is a node of its own. The handler's sign-in reaches the graph and its tools in the graph's context (`context_schema`, read through `ToolRuntime`), never in the config, whose values LangGraph saves with each checkpoint. The Copilot is an AgentCore app of its own, made with `BedrockAgentCoreApp`, with one entrypoint and each turn's work registered as an async task, as the claim agent's AgentCore app does, and it is synchronous throughout, as the claim agent is. `labs/week3day4_lab1.ipynb` and `labs/undercoverlab/` show a pause in one Runtime session resumed in another. Its memory is `AgentCoreMemoryStore` as a LangGraph store, as the claim agent's memory is, with the Memory itself made as in `labs/week3day3.ipynb`. It reaches the context layer over MCP with `MultiServerMCPClient`, as in `labs/week2day2.ipynb`, and through the Gateway as in `labs/week3day2_lab2.ipynb` and `labs/week3day3.ipynb`. `labs/week3day4_lab2.ipynb` deploys the claim agent and points the app at it, and `labs/week3day5_lab1.ipynb` deploys the Copilot beside it, so please match the names that notebook uses. Read these notebooks without running them. Where a notebook and this document differ, follow this document. Include this sidenote in your plan too.

This plan follows that sidenote. The notebooks are read and not run. Nothing here creates or changes an AWS resource. Where a notebook and `docs/COPILOT.md` differ, the brief wins.

| The notebook | This plan, from the brief |
|---|---|
| Lab 1 deploys both runtimes, points Lambda at them, and has the handover on the deployed dashboard | The product learns both laptop and Runtime routes. Deployment stays in the notebook |
| Runtime names `undercover_default_agent` and `undercover_default_copilot`; Memory `undercover_copilot_memory` | Match those names in `agentcore/` and the Copilot's Memory setting |
| The Copilot's Memory strategies file notes under `/handlers/{actorId}/preferences/` and `/handlers/{actorId}/facts/` | The code uses those namespaces. Creating the Memory stays in the notebook |

`docs/PLAN.md` and the later plan files stay as they are. This file is the one we tick off. The six steps are one phase each. Each phase is built, checked, ticked here, written into `docs/STATUS.md`, and committed. The live checks run once, after the sixth phase, on one fresh seed. A phase's automated checks are part of that phase. A check that needs `npm run dev` or a model waits for the live section.

## Where the brief's notes and this build differ

The notes describe the product as it should feel. This build already has the claim agent, the dashboard and the AgentCore runtime. Each note's intent is kept.

- There is no `agent/api.py` or `agent/harness.py`. The claim agent calls the app through `backend()` in `agent/tools.py`, which always sends `UNDERCOVER_API_KEY`. The Copilot is a new part beside it, with its own client, so it never sends that key. The improver stays on `agent/improver_api.py`.
- The claim graph, the dispatcher and the improver stay as they are. The Copilot is a second graph and a second AgentCore app. A start from the Copilot uses the same dashboard dispatch and evaluation routes. Today those routes ask the claim agent, which creates the run only after it has already answered `accepted`. Phase 1 changes `agent/entrypoint.py` so a dispatch or evaluation creates that run before it answers, returns `run_id`, then works the existing run in the background. `_run` must not create a second run. The dispatcher and the claim graph are not edited for this.
- Sign-in is `require_handler` and `require_senior` in `backend/auth.py`. Copilot routes use a stricter helper: they refuse a request that carries `X-API-Key`, then require the signed-in handler who owns the conversation. `require_handler` today ignores the key, so this helper is new.
- Activity today is on a claim. The Copilot keeps conversations, turns, messages and steps in the app. LangGraph checkpoints are for the graph, not for the sidebar.
- `GET /api/evaluations/{run_id}` includes each copy's `handler_outcome` and `handler_payout`. The Scoreboard keeps that. The Copilot never calls that payload. It uses a sanitized run read that has measures and status, not the labeled decisions.
- `GET /api/dispatches/current` already returns the latest dispatch and, once finished, the counted summary. "What needs me" is worked out in code from that run plus the queue, including every sent-back claim the agent has not taken, not only those in the run.
- Finding a customer by name does not exist. Policies are `GET /api/policies/{policy_id}`. Email, phone, address and date of birth stay out of the API, as the pilot decided.
- The claim agent reads `MODEL_NAME` in one place in the agent package for the claim model and the security check. The Copilot does not read it. Each turn asks the app who is signed in, and that answer also names the Copilot's model: `openai/gpt-6-luna` at low reasoning effort, or `MODEL_NAME` with no effort set.
- `agentcore/cdk/lib/cdk-stack.ts` today gives every runtime `UNDERCOVER_API`, `UNDERCOVER_GATEWAY_URL` and `UNDERCOVER_MEMORY_ID`. Phase 3 gives both runtimes the app and the Gateway, the claim runtime the claim Memory, and the Copilot runtime `UNDERCOVER_COPILOT_MEMORY_ID`. The Copilot never receives the claim agent's Memory id. `runtime/policy.json` today allows only `undercover_memory-*`. The Copilot runtime gets its own policy for the Gateway and `undercover_copilot_memory-*`.
- `npm run check:runtime` imports `runtime.main`. Phase 3 also imports `runtime.copilot` the same way.
- The existing end-to-end tests have no sidebar. Phase 5 keeps them passing with the sidebar open the first time, and adds a stand-in Copilot on its own port.

## How a conversation moves

A conversation's id is the LangGraph thread id, the Runtime session id and the Memory session. It is 33 to 100 letters, digits and hyphens: `copilot-` plus a UUID.

| From | What happens | To |
|---|---|---|
| No conversation | The handler sends a message | A conversation and a turn at `working` |
| `working` | The graph finishes an answer | That turn `done` |
| `working` | The graph is ready to sign off | That turn `waiting_for_confirmation` |
| `waiting_for_confirmation` | Sign off and pay, or Cancel | That turn `working` again, then `done` |
| `working` | The graph raises | That turn `failed`, with a short message |
| `working` | 20 minutes since the turn started, or since the handler answered its confirmation | That turn `stopped`. A new message is allowed |
| `waiting_for_confirmation` | Time passing | Stays waiting. It is never `stopped` |
| `done`, `failed` or `stopped` | A new message | A new turn at `working` |

Statuses are stored on the turn, not derived in the sidebar. `working`, `waiting_for_confirmation`, `done`, `failed` and `stopped` are the stored values. A list or a new message expires a `working` turn whose clock is older than 20 minutes with a conditional update to `stopped`. The clock is `turn_started_at`, or `confirmation_answered_at` once the handler has answered a confirmation.

One turn at a time: starting a turn is an atomic conditional update on `current_turn_id`. A second message while the current turn is `working` is 409. A turn `waiting_for_confirmation` is not working; the message box asks the handler to answer the card first. Two requests at once cannot both start a turn.

Every Copilot write that mutates a turn (a step start or finish, a pause, a finish, a failure) carries that `turn_id`. The app accepts it only while that turn is still the conversation's `current_turn_id` and is in a status that allows the write. A stale worker after `stopped` is 409 and does not change the new turn.

The sign-in is on each request from the dashboard to the app to the Copilot. On the laptop it is the `Authorization` header. On Runtime, `invoke_agent_runtime` does not keep inbound HTTP headers, so the token travels in the invocation payload, is copied into graph context (`context_schema`, read through `ToolRuntime`) before the graph runs, and is dropped from anything that is saved. It is not graph state, not the checkpointer config, not a step, not a message, not memory and not a log line. The payload is not logged.

Limits: a handler message is at most 4,000 characters; a customer name search is at most 100; a stored step result is trimmed to 4,000 characters. Longer input is 422.

Errors: 401 when the sign-in is missing or rejected; 403 when the handler may not sign off; 404 for a missing conversation or one owned by someone else; 409 when the turn cannot move.

## The Copilot's loop

A hand-written `StateGraph` in `agent/copilot_graph.py`. `create_agent` is not used.

| Node | What it does |
|---|---|
| `identify` | `GET /api/me` with the handler's sign-in. If the app does not accept it, the turn fails before any model call |
| `recall` | When `UNDERCOVER_COPILOT_MEMORY_ID` is set, search `/handlers/{handler_id}/preferences/` and `/handlers/{handler_id}/facts/` for what bears on the message, using the conversation id as the Memory session. Record a working then done (or failed) step. The actor id is the handler id from `/api/me`, never a name from the model. A Memory error is logged without the token and the turn continues |
| `agent` | Call the model the app named, with the Copilot's instructions from `GET /api/copilot/instructions` and the tools. Count every model reply, including after a confirmation. At most 25 model calls: the next would-be call ends the loop with a short message, then `remember` |
| `tools` | LangGraph `ToolNode`. App tools go through the Copilot's client with the handler's sign-in. Context tools use the claim agent's route: the Gateway when `UNDERCOVER_GATEWAY_URL` is set (context tools only), otherwise `MultiServerMCPClient` to the context layer. Each tool starts a step, then finishes it. A wait for a run polls in this process, every few seconds, for at most 15 minutes, and does not call the model while it waits |
| `confirm` | Starts with `GET /api/me` (this runs on resume, because LangGraph restarts an interrupted node from the top), then `interrupt()`. On resume, Sign off and pay calls the sign-off route as the handler; Cancel does not. Then a `ToolMessage` for the original `tool_call_id` goes back to `agent` |
| `remember` | After the answer, save only the handler's message and the Copilot's answer to that handler's memory, session the conversation id. No tool calls, no tool results, never the sign-in. A Memory error is logged without the token and the answer still stands |
| `finish` | Tell the app this `turn_id` ended, with the answer, the model-call count, the cost of every reply, and active working seconds (the wait for confirmation is not included) |

Edges: `START → identify → recall → agent`. `agent` goes to `tools` while the model asks for tools, otherwise to `remember`. `tools` goes to `confirm` when the last tool result is a successful `request_sign_off` (`{"pause": true, "claim_id": ..., "tool_call_id": ...}` stored on state), otherwise back to `agent`. `confirm` returns to `agent`. `remember → finish → END`.

`request_sign_off` runs inside `ToolNode`. In code it checks that this handler may sign off and that the claim is waiting for sign-off. On success it records the pause with the app (card fields from records, not from the model) and returns the pause payload. A handler who cannot, or a claim that is not waiting, gets a tool result and no pause; the graph stays in the tools loop. The `confirm` node does not record the pause, so a resume does not record it again.

Nodes that call out use a `RetryPolicy`, as the claim graph does. Progress is saved after every step (`durability="sync"`). The Copilot reuses `graph.checkpointer()`: without `DATABASE_URL` that is one in-memory saver; with it, a `PostgresSaver` on a process-local pool of at most 4. Conversation thread ids never match a claim's.

The Copilot is synchronous, including on Windows. MCP calls use the claim agent's `run_sync`. `asyncio.run` is not used.

A graph exception is caught in the AgentCore task: that `turn_id` is marked `failed` with a short message, the async task is completed, and no further writes from that worker are accepted once a newer turn is current.

## Tools

Lookups, all as the signed-in handler:

| Tool | App or context |
|---|---|
| `get_claim`, `list_claims`, `list_activity` | Existing reads |
| `get_policy` | Existing read |
| `get_customer`, `find_customer` | New reads |
| `get_current_dispatch` | Existing read, plus the code-built `needs_handler` object |
| `list_run_measures`, `get_run` | New sanitized reads. Status, cost and evaluation measures. No `handler_outcome`, `handler_payout`, handler reason or held-out answer. `get_run` is the wait target |
| `get_settings` | Existing read |
| `over_limit_sign_offs` | New read: how many queue claims were paid over the approval limit, and how many of those have a handler's sign-off |
| `lookup_term`, `describe_fields`, `get_plan`, `get_claim_rules`, `lookup_reference`, `read_wording`, `read_manual` | The claim agent's seven context tools, same names, same route |
| `search_memory` | Only when the Copilot's Memory setting is set. Shown as a card. The `recall` node is the lookup that always runs at the start of a turn |

Actions:

| Tool | What it does |
|---|---|
| `start_dispatch` | `POST /api/dispatches` with `n` from the handler, or `agents_at_once` from Settings when they do not say. Returns the `run_id` or the app's refusal |
| `start_evaluation` | `POST /api/evaluations` for `queue` or `held_out`, `all` or `tiny`, with Settings' `n` unless the handler says otherwise. Returns the `run_id` |
| `wait_for_run` | Poll `GET /api/runs/{run_id}` until that same id is finished or stopped, or 15 minutes have passed. While it polls, its step stays `working`. For a finished dispatch it returns `needs_handler` from code: held payouts on that run, referred and left-for-handler on that run, and every queue claim whose status is sent back |
| `send_back` | `POST /api/claims/{claim_id}/send-back` with the note |
| `request_sign_off` | Permission and status check, then pause. It does not pay |
| `pilot_criteria` | In code: the three figures from `get_run` when that evaluation finished, Settings' accuracy objective, and `over_limit_sign_offs`. The model never works the numbers out |

Anything else the dashboard can do (settings, configuration, a round) is not a tool. The instructions say the Copilot cannot do it yet and where on the dashboard to do it.

`pilot_criteria` is how "Are we meeting the success criteria we agreed?" is answered. The instructions say: start a whole held-out evaluation with Settings' `n`, wait for that run, then call `pilot_criteria` with that `run_id`. If the start is refused, or the wait times out or the run did not finish, `pilot_criteria` is still called without a finished evaluation so the third criterion is reported and the first two are omitted. Tests call the tool directly with a stub model, so the figures never come from the model.

A card shows the Copilot's own tool name (`lookup_term`, `get_claim`), not the Gateway's published name (`undercover-context___lookup_term`). The brief contrasts those two names; the sidebar follows the Copilot's name, as in `get_claim CLM-1012`.

## Files

The Copilot's code lives in the `agent` package, because Runtime packages `runtime/` and `agent/`.

| File | Role |
|---|---|
| `backend/instructions_copilot.md` | Goal, who it works for, what it can see and do, the three criteria, how to answer. Not a numbered list of steps |
| `backend/copilot.py` | Conversations, turns, messages, steps, seed cleanup |
| `backend/copilot_service.py` | The app's only way to call the Copilot, laptop or Runtime |
| `agent/copilot_api.py` | The Copilot's only way to call the app, with the handler's sign-in |
| `agent/copilot_tools.py` | The model's tools |
| `agent/copilot_graph.py` | The `StateGraph` |
| `agent/copilot.py` | The `BedrockAgentCoreApp` |
| `runtime/copilot.py` | The file Runtime starts for the `copilot` runtime: import `app` from `agent.copilot` and run it |
| `runtime/copilot-policy.json` | Gateway plus `undercover_copilot_memory-*`, used only by the Copilot runtime |
| `dashboard/src/Copilot.tsx` | The sidebar |
| `dashboard/src/copilot.ts` | Conversation, turn, step and confirmation types |

## API

Every new operation has an `operation_id`, a one-line docstring and no optional inputs. Copilot handler routes refuse `X-API-Key`, then require the signed-in owner.

`GET /api/conversations/{id}` returns the conversation, its ordered messages (handler and Copilot), the current turn (status, confirmation card when waiting, usage) and its steps.

| Method | Path | operation_id | Body |
|---|---|---|---|
| GET | `/api/me` | `get_me` | |
| GET | `/api/copilot/instructions` | `get_copilot_instructions` | |
| GET | `/api/customers/{customer_id}` | `get_customer` | |
| POST | `/api/customers/search` | `search_customers` | `{name}` |
| GET | `/api/over-limit-sign-offs` | `over_limit_sign_offs` | |
| GET | `/api/runs/{run_id}` | `get_run` | |
| GET | `/api/run-measures` | `list_run_measures` | |
| GET | `/api/conversations` | `list_conversations` | |
| POST | `/api/conversations` | `create_conversation` | `{message}` |
| GET | `/api/conversations/{conversation_id}` | `get_conversation` | |
| POST | `/api/conversations/{conversation_id}/messages` | `post_copilot_message` | `{message}` |
| POST | `/api/conversations/{conversation_id}/confirmation` | `answer_copilot_confirmation` | `{accepted}` |
| POST | `/api/conversations/{conversation_id}/steps` | `start_copilot_step` | `{turn_id, name, category, input}` |
| POST | `/api/conversations/{conversation_id}/steps/{step_id}` | `finish_copilot_step` | `{state, result}` |
| POST | `/api/conversations/{conversation_id}/turn` | `record_copilot_turn` | `{turn_id, status, answer, model_calls, cost, seconds}` |
| POST | `/api/conversations/{conversation_id}/pause` | `pause_copilot_turn` | `{turn_id, claim_id, customer_name, amount, reason}` |

`GET /api/me` returns `handler_id`, `name`, `email`, `can_approve_over_limit`, `model` and `reasoning_effort`. `accepted` on a confirmation is `true` for Sign off and pay and `false` for Cancel. `category` is one of `claims`, `records`, `context`, `agent`, `memory`, `action`. `state` on finish is `done`, `refused` or `failed`. `start_copilot_step` returns `{step_id}` and stores `working` with `started_at`.

`GET /api/runs/{run_id}` is the handler-readable wait target. For an evaluation it returns status and the aggregate measures, not per-claim handler decisions. For a dispatch it returns status, the counted summary and `needs_handler`. `GET /api/run-measures` lists evaluation runs newest first, measures only.

`POST /api/dispatches` and `POST /api/evaluations` keep their handler check and still ask the claim agent. After phase 1 they return `{status, run_id}` when the agent accepted, and 409 with the agent's reason when it refused. A refusal creates no run. If the background task cannot be registered, that run is marked stopped. An exception in the background work stops that same run. The dashboard can ignore the extra field.

## Confirmation

1. `request_sign_off` checks permission and status. Failure is a tool result, no card.
2. Success records the pause (`waiting_for_confirmation`) and returns `{pause: true, claim_id, tool_call_id}`.
3. `confirm` asks `/api/me`. A rejected sign-in fails the turn with no sign-off and no further model call.
4. `interrupt()`. The sidebar already has the card from the app.
5. The handler's answer is an atomic update: only `waiting_for_confirmation` on this `turn_id` becomes `working` and sets `confirmation_answered_at`. A second click is 409 and does not invoke the Copilot again.
6. The app then asks the Copilot to `resume` with the conversation id, `accepted`, and the current sign-in. If that invoke fails, the turn stays `working` (the answer was recorded) or is returned to `waiting_for_confirmation` only when the Copilot never started; the handler can retry. Prefer: the answer is stored first as `working`, invoke follows, a failed invoke leaves `working` with a short error that a later message can continue from, and does not pay twice because sign-off itself is the app's 409 on a second pay.
7. On resume, `confirm` asks `/api/me` again, `interrupt()` returns the answer, Sign off and pay posts to the existing sign-off route, Cancel does not. A `ToolMessage` is appended for `tool_call_id`. `agent` writes the explanation.

## Phase 1: Records the Copilot can use

Give the Copilot, and the dashboard, the reads and conversation store the later phases need. No model and no sidebar yet.

Tables:

- `conversations`: `conversation_id`, `handler_id`, `title` (the first message), `current_turn_id`, `created_at`
- `copilot_turns`: `turn_id`, `conversation_id`, `status`, `turn_started_at`, `confirmation_answered_at`, `finished_at`, `answer`, `model_calls`, `cost`, `seconds`, confirmation card fields
- `copilot_messages`: `id`, `conversation_id`, `turn_id`, `role` (`handler` or `copilot`), `body`, `created_at`
- `copilot_steps`: `step_id`, `turn_id`, `name`, `category`, `input`, `state`, `result`, `started_at`, `finished_at`

`npm run seed` clears them with the rest of the database.

Creating a conversation mints a `copilot-` UUID, stores the handler message, opens a `working` turn, sets `current_turn_id`, and asks the Copilot service to start that turn. Until phase 3 the service is a stand-in in the tests. A later message on a `done`, `failed` or `stopped` conversation opens a new turn the same way.

Phase 1 also changes `agent/entrypoint.py` as above so a stubbed start can return `run_id`.

Tests never call a model, AWS, Supabase Auth or the Gateway.

- [x] `GET /api/me` as Dana returns her handler id, name, `can_approve_over_limit` true, model `openai/gpt-6-luna` and reasoning `low`. With `MODEL_NAME=openrouter/free` the model is that name and reasoning is `default`. Without a sign-in it is 401. A request that also sends the agent's key is 401 as the agent's. `GET /api/copilot/instructions` returns the Copilot file, not the claim-agent configuration.
- [x] `POST /api/customers/search` with `{name: "Maya"}` returns Maya Patel and her id. `GET /api/customers/{id}` returns her name, her policies, earlier claims and claims in the queue, and does not include email, phone, address or date of birth. An unknown id is 404. A name over 100 characters is 422.
- [x] `GET /api/over-limit-sign-offs` with no payouts over the limit returns paid 0 and signed off 0. After an over-limit payment with Dana's sign-off, paid 1 and signed off 1. The approval limit in the payload matches Settings.
- [x] Creating a conversation as Dana stores the handler message, lists it for Dana newest first titled with that message, and returns 404 to Marcus for that id. A second message while status is `working` is 409. Two overlapping creates on one conversation leave a single current turn. Recording a failed turn leaves a short Copilot message, and a later handler message is accepted as a new turn. `GET` returns both turns' messages in order.
- [x] A `working` turn older than 20 minutes is stored as `stopped` on list or on a new message. A turn `waiting_for_confirmation` is not stopped after 20 minutes. A step, pause or finish for a `turn_id` that is no longer current is 409 and leaves the new turn unchanged.
- [x] After a stubbed agent start, `POST /api/dispatches` and `POST /api/evaluations` as a handler each return a `run_id`. A refused start is 409 with that reason and creates no run. `GET /api/runs/{run_id}` for a finished dispatch includes `needs_handler` with a sent-back queue claim that was not in the run. `GET /api/runs/{run_id}` for an evaluation has measures and no `handler_outcome` or `handler_payout`.
- [x] Starting a step then finishing it as `done` is visible as `working` in between. A conversation read, a message and a pause that also send the agent's key are refused.
- [x] `uv run pytest -q backend/tests` passes.

## Phase 2: The Copilot graph

Build the loop, the tools, the pause and the memory against a stub model and stand-ins. The AgentCore app and the sidebar wait for the next phases.

Instructions live in `backend/instructions_copilot.md` and are loaded with `GET /api/copilot/instructions`. They name the three success criteria in `docs/SPEC.md` (added in this phase): straight through at least 70% on the whole held-out set; accuracy at or above Settings' accuracy objective on that set; every payout over the limit paid in the queue has a handler's sign-off, and the criterion is met when none has been paid over the limit yet.

Context: a `context_schema` with the sign-in token. Tools read it through `ToolRuntime` and pass it to `agent/copilot_api.py`. Checkpoints, steps, messages, the pause payload, memory puts and log messages are asserted not to contain the token.

`wait_for_run` takes the poll interval and the time limit as arguments the tests can shorten. Live use is a few seconds and 15 minutes.

When Memory is unset, `recall` and `remember` record nothing and the graph still runs. When it is set, they use `AgentCoreMemoryStore` with actor the handler id and session the conversation id.

Automated durability uses one saver object (in-memory is enough) that outlives two compiled graphs. Tests never open Supabase or Postgres. The live check after `npm run dev` restarts is the product proof.

- [x] A stubbed turn calls `identify`, then `recall`, then the model, then a lookup tool, then `finish`. The conversation is `done` with the model's answer stored as a Copilot message. Steps include a `working` then `done` tool card. Model calls, cost and seconds are stored. The system prompt is `GET /api/copilot/instructions`.
- [x] A missing or rejected sign-in ends the turn with a failure message and no model call. The same on a resumed confirmation: `/api/me` runs, there is no sign-off and no model call.
- [x] `request_sign_off` for Marcus on an over-limit claim does not interrupt and the tool result says he cannot. For Dana it records the pause, then `confirm` interrupts. A new graph on the same saver resumes with the token in context, calls `/api/me`, pays on `accepted: true`, and does not pay on Cancel. The card's amount and reason match the claim record. Work before the pause is not run again. A second confirmation post is 409 and does not resume the graph.
- [x] Starting a dispatch the app refuses returns that reason to the model and does not wait. A stubbed wait polls `GET /api/runs/{run_id}` for that id, sees running then finished, and returns `needs_handler`. A wait that hits the time limit says the work is still going; its step was `working` during the wait.
- [x] `pilot_criteria` after a finished held-out evaluation returns each criterion's target, figure and whether it is met, from `get_run`, Settings and `over_limit_sign_offs`, not from the model. With no over-limit payments the third is met. When the evaluation is missing, stopped or still going, the first two have no figures and the third is still present. Tool results and steps contain no handler outcome, handler payout, handler reason or held-out answer.
- [x] With a stand-in store, `recall` searches `/handlers/{handler_id}/preferences/` and `/handlers/{handler_id}/facts/` with the handler id from `/api/me` and the conversation as session, and `remember` puts only the human message and the answer. A second handler's turn does not read the first's puts. With the Memory id unset, those nodes are skipped and the turn still finishes. A store error leaves the answer in place.
- [x] Checkpoints, recorded steps, messages and memory puts do not contain the sign-in. The Copilot client's requests send `Authorization` and never `X-API-Key`. A 26th model call is not made; the turn ends with a short message.
- [x] `uv run pytest -q` passes. Coverage of `backend` and `agent` stays at or above 80%.

## Phase 3: The Copilot as an AgentCore app

`agent/copilot.py` is a `BedrockAgentCoreApp`. Nothing happens at import. The first request gets ready: on Runtime it fetches only `OPENROUTER_API_KEY` and `DATABASE_URL` from Identity, then opens the checkpointer. It does not fetch `UNDERCOVER_API_KEY`. On the laptop it asks for no key. Health is `{"operation": "health"}` → `{"healthy": true}`.

Operations: `health`; `turn` (conversation id, turn id, message, sign-in token); `resume` (conversation id, turn id, `accepted`, sign-in token). Each turn or resume is `add_async_task`, and the entrypoint answers at once. The token is moved into graph context and is not kept on the payload object afterwards. The graph runs on a thread, synchronous as the claim agent is. On Runtime it serves on port 8080. On the laptop, `npm run dev` serves `agent.copilot:app` on `127.0.0.1:8081` with reload. The app reaches it at `UNDERCOVER_COPILOT`, default `http://127.0.0.1:8081`.

`backend/copilot_service.py` is the only caller. On the laptop it posts to `/invocations` with the handler's `Authorization` and the payload, and no agent key. When `UNDERCOVER_COPILOT_RUNTIME` is set it uses `invoke_agent_runtime` with `runtimeSessionId` equal to the conversation id, the payload including the token, and no key. While Runtime is starting or stopping a session, a conflict is retried a few times over a few seconds, because the call has not reached the Copilot. Other errors are not retried that way.

`runtime/copilot.py` imports `app` from `agent.copilot`. `agentcore/agentcore.json` gains a second runtime named `copilot`, same package, entrypoint `copilot.py`, `additionalPolicies` pointing at `copilot-policy.json`, platform V2 as the stack already sets. One `agentcore deploy` deploys both. The CDK stack passes `UNDERCOVER_API` and `UNDERCOVER_GATEWAY_URL` to both runtimes, `UNDERCOVER_MEMORY_ID` only to `agent`, and `UNDERCOVER_COPILOT_MEMORY_ID` only to `copilot`, reading them from `agentcore/.env.local` as today. On Runtime the Copilot's context tools always go through the Gateway. No AWS resource is created in this phase.

`docs/TECH_STACK.md` Deployment names the Copilot runtime, its Identity credentials, its `.env.local` settings, `UNDERCOVER_COPILOT` and `UNDERCOVER_COPILOT_RUNTIME`. `docs/CODE_STANDARDS.md` adds the Copilot as a part: one client (`agent/copilot_api.py`), the app calls it only through `backend/copilot_service.py`, the AgentCore app is `agent/copilot.py` on port 8081, sign-in is graph context. `docs/PROCESS.md` starts the Copilot from `npm run dev` and notes the Playwright stand-in.

- [x] `uv run --isolated --only-group runtime python -c "import runtime.copilot"` from a temporary directory succeeds. Posting `{"operation": "health"}` to that app returns `{"healthy": true}`. Importing `agent.copilot` does not open a database or fetch credentials.
- [x] A turn payload is accepted at once, the graph runs off the request thread, and a second turn on the same conversation while it is working is refused by the app (409), not by the Copilot process. A graph exception marks that `turn_id` failed and completes the async task.
- [x] The laptop client sends the handler's Authorization and never the agent's key. With `UNDERCOVER_COPILOT_RUNTIME` set, a stand-in runtime client is invoked with that conversation id as the session id and the token in the payload. A conflict on invoke is retried; a different error is not. Captured logs of the invoke do not contain the token.
- [x] `agentcore/agentcore.json` lists runtimes `agent` and `copilot`. The agent's policy still names `undercover_memory-*`. The Copilot's policy names `undercover_copilot_memory-*` and the Gateway, and does not name `undercover_memory-*`. The stack's settings match Deployment. `npm run check:runtime` imports both `runtime.main` and `runtime.copilot`.
- [x] `uv run pytest -q` passes.

## Phase 4: The sidebar

A sidebar on the right of every signed-in page. The first visit in a browser leaves it open. Collapsing it stores that choice in `localStorage`. On a wide window the page sits beside it and stays usable; on a narrow window the sidebar overlays the page. Sign-in has no sidebar.

Chat: handler messages on the right, Copilot on the left, from the app's message list. Answers are markdown via `react-markdown` with `remark-gfm` for tables, raw HTML off. Claim ids in paragraphs, lists and table cells link to `/claims/:id`. Tool cards: icon by kind, the Copilot's tool name, the main input, and working / done / refused. Working shows a spinner and seconds so far from `started_at`; done shows the time it took. Action cards stand apart from lookups. Clicking a card opens the request and a trimmed result, with file and owner on a context-layer result. Cards arrive with a short animation. A small working indicator sits under the last step until the answer appears. The answer's footer is small print: model calls, cost, active seconds.

Empty state: greet the handler by first name and offer a few suggested questions. Top: New conversation, and earlier conversations newest first, titled with the first question. Foot: "Ask the Copilot", Enter sends, Shift+Enter a new line, disabled while a turn is `working`; "Signed in as" with the handler's name. While a confirmation waits, the box asks them to answer the card first. The card: claim, customer, amount, agent's reason, Sign off and pay, and Cancel.

The sidebar polls about once a second while status is `working`, and not when idle. Answers are not streamed. `dashboard/src/auth.ts` keeps `expires_at`. Before each Copilot message and each confirmation answer, if fewer than 20 minutes remain it calls Supabase `refreshSession`, publishes the new token, then sends. If refresh fails, it does not send and the handler is asked to sign in. Pages keep polling their own data as they do today.

Brand: Instrument Sans, Instrument Serif for a short greeting line, JetBrains Mono for ids and money, the existing surfaces and the five colours. No edge borders.

- [x] Vitest: a signed-in shell shows the sidebar open, collapsing stores the choice, and a second render reads it back.
- [x] Vitest: an empty conversation greets Dana by first name. A working turn shows a tool card then a markdown answer with a claim link, a list and a small table. Raw HTML in an answer is not executed. A confirmation card shows the amount from the conversation payload and disables the message box.
- [x] Vitest: New conversation clears the thread. The list shows two conversations newest first. A failed turn shows the error and still accepts a typed message. Two handler messages and two answers render in order.
- [x] Vitest: a session with more than 20 minutes left is not refreshed; one with less is refreshed before the post; a failed refresh does not post.
- [x] The claim, queue, scoreboard, configuration, improvement and settings pages still render with the sidebar mounted.
- [x] `npm run check:ts` passes, including 80% coverage.

## Phase 5: End-to-end tests and the product documents

A stand-in Copilot on port 8007, given the app's address. Playwright sets `UNDERCOVER_COPILOT` to it and leaves `UNDERCOVER_COPILOT_RUNTIME` empty. The stand-in plays a scripted turn through the app with the handler's sign-in: a lookup step, an action step, a refusal step, a pause with a confirmation card, then a formatted answer. It never sends the agent's key.

Existing specs run with the sidebar open (the default). They still find the queue, a claim, sign-off, dispatch and the scoreboard. New specs cover the sidebar's lookup, action, refusal, confirmation and answer.

`docs/SPEC.md` has the three success criteria. `docs/TECH_STACK.md` names the Copilot graph, its app, its client, the sidebar and Deployment. `docs/CODE_STANDARDS.md` has the Copilot part. `docs/PROCESS.md` starts port 8081 and the e2e stand-in. `docs/STATUS.md` matches the product.

- [x] End-to-end: the sidebar is open on `/`, the queue is usable, and the existing queue, claim, sign-off, dispatch, evaluation, scoreboard, instructions and dark-mode checks still pass.
- [x] End-to-end: a scripted turn shows a lookup card, an action card, a refusal, a confirmation card that pays only after Sign off and pay, and a formatted answer with a claim link. The stand-in's calls to the app used the handler's Authorization and not `X-API-Key`.
- [x] End-to-end: Marcus is not shown a confirmation card when the scripted Copilot would sign off; the sidebar shows he cannot.
- [x] `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/CODE_STANDARDS.md`, `docs/PROCESS.md` and `docs/STATUS.md` describe the Copilot. `GET /api/agent/openapi.json` still lists the claim agent's six operations.
- [ ] `npm run check` is green with `.env` moved out of the way.

## Phase 6: Live checks

One `npm run seed`, then `npm run dev`, on the default model, on the direct route, with Copilot memory off. `UNDERCOVER_COPILOT_RUNTIME` and `UNDERCOVER_AGENT_RUNTIME` are unset. Stop any `agentcore dev` that is holding 8080 or 8081.

Signed in as Dana Whitfield, one conversation, the five handover questions. Every figure in the last answer is checked against the Scoreboard and the claims' pages. Then restart `npm run dev` and pick that conversation up, including its transcript. Signed in as Marcus Oyelaran, a request to sign off is declined with the reason. Check the sidebar in light and dark mode through the Playwright MCP server. Report what the runs spent. The deployment notebook, not this plan, checks Memory on the deployed product.

- [ ] "Work the queue with 10 agents and tell me what needs me" starts a dispatch of 10, waits until it finishes, and the answer's held payouts, referrals, left-for-handler and sent-back claims match the queue and `needs_handler`.
- [ ] "Why does CLM-… need me?" about one held payout matches that claim page's decision and reason.
- [ ] "Send it back with a note" leaves that claim sent back with the note, visible on the claim page.
- [ ] "Sign off on another one" shows a confirmation card whose amount matches the claim, pays only after Sign off and pay, and the claim page shows decided and paid.
- [ ] "Are we meeting the success criteria we agreed?" starts a whole held-out evaluation, waits, and the table's straight-through share, accuracy, accuracy target and over-limit counts match the Scoreboard and Settings and `GET /api/over-limit-sign-offs`.
- [ ] After restarting `npm run dev`, that conversation is still in the list with every handler message, Copilot answer and step.
- [ ] As Marcus, a sign-off request is refused with the reason, and no confirmation card is shown.
- [ ] Light and dark sidebar: Sea Green / Marigold / Coral / Cerulean / Raspberry as specified, readable money and claim ids, no edge border on the panel.
- [ ] The report states the OpenRouter spend for the dispatch, the evaluation and the Copilot turns.
- [ ] `npm run check` is green with `.env` moved out of the way.

## Not in this plan

- Streaming answers word by word.
- Stopping a turn partway.
- The Copilot reading the claim agent's memory of customers.
- Sharing, renaming or deleting conversations.
- Changing settings, the configuration or improvement rounds through the Copilot.
- Langfuse tracing for the Copilot.
- Creating or changing anything on AWS, including the Copilot Memory. The deployment notebook does that.
- Automated tests that open Postgres or Supabase. Durability in `npm run check` is a saver shared by two compiled graphs. Laptop restart with `DATABASE_URL` is a live check.
