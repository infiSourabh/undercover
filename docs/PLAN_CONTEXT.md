# Context plan

SIDENOTE (from the brief): For consistency with the course, please read `labs/week3day3.ipynb`, which deploys the app and the context layer, creates the Gateway and the memory, and runs the agent against them, without running it. Where the notebook and this document differ, follow this document. Include this sidenote in your plan too.

This plan follows that sidenote. The notebook is read and not run. Nothing here creates or changes an AWS resource. Where the notebook and `docs/CONTEXT.md` differ, the brief wins:

| The notebook | This plan, from the brief |
|---|---|
| It creates the context Lambda, the Gateway targets and the memory, and writes `UNDERCOVER_GATEWAY_URL` and `UNDERCOVER_MEMORY_ID` into `.env` | The product learns to use those settings when they are set. The deployment that creates them stays in the notebook |
| It calls the Gateway's tools directly, named `undercover-app___…` and `undercover-context___…` | The model keeps the agent's own tool names. The wrappers call the Gateway under those names on that route |
| It searches memory with the AgentCore data-plane API | The claim graph uses `AgentCoreMemoryStore` from `langgraph-checkpoint-aws`, as the brief's notes describe |
| A context tool returns MCP content blocks | The model sees the tool's text. A refusal is a refusal, on both routes |

`docs/PLAN.md` and the later plan files stay as they are. This file is the one we tick off. The five steps are one phase each. Each phase is built, checked, ticked here, written into `docs/STATUS.md`, and committed. The live checks run once, after the fifth phase, on one fresh seed.

## Where the brief's notes and this build differ

The notes describe the reference build. This build took another path. Each note's intent is kept.

- There is no `agent/api.py`, `agent/connection.py` or `agent/harness.py`. The claim agent calls the backend through `backend()` in `agent/tools.py`. The graph is `agent/graph.py`. Its nodes are `screen`, `agent`, `tools`, `decide`, `record`, `sign_off` and `pay`. The improver calls the backend through `agent/improver_api.py`. Those stay two clients.
- The model's tools today are `get_claim`, `list_sections`, `read_section` and `calculate_payout`, and each one takes `claim_id` from the model. `get_policy` and `get_claim_history` exist on the app and are not tools yet. Decisions and payments are graph nodes. Phase 1 keeps decisions as a node and puts the model's tools, and the payment, on the route the settings choose.
- The run id already travels on the graph state. The claim id, the policy id and the customer id join it there. Tools read them from that state. They are not a context variable and not a global. `run_tag` stays the Langfuse tag it is now.
- Activity is one text column. The claim page renders that list. There is no Sections read panel. Phase 5 adds the step kinds and the Context used panel on this page.
- The decision row stores `outcome`, `payout`, `explanation` and `policy_section`. The request body uses those names. Phase 3 adds the section 14 fields under the names in `context/data_dictionary.yaml` and leaves the existing names in place, so the suites keep their expected payouts. One helper per suite records the calculation and sends the maker.
- Seeding and the engine are `seed` and `make_engine` in `backend/db.py`. Documents are split in `backend/store.py` on `## ` headings. The agent's API document is `AGENT_OPERATIONS` in `backend/main.py`. The improver's tool sentence is the string in `agent/improver.py`, which is this build's `backend/instructions/improver.md`.
- Instructions are the versioned text from `backend/instructions_claim.md`. They do not yet end with the two documents. Phase 2 appends the documents table when the claim agent loads a version. The stored version stays the instructions file.
- `pyproject.toml` already has a `server` group, and `npm run check:server` is the import check. Phase 2 adds the `context` group beside it. `boto3`, `langchain-mcp-adapters` and `mcp` are already dependencies. `pyyaml` and `langgraph-checkpoint-aws` are not.

## The two routes

`UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_CONTEXT` and `UNDERCOVER_MEMORY_ID` are read when `claim_graph` builds a graph, not when `agent` is imported. The command line loads `.env` after its imports, and a graph built then still sees them.

| Setting | What the graph does |
|---|---|
| `UNDERCOVER_GATEWAY_URL` set | The model's tools and the payment are MCP tools on that Gateway, over streamable HTTP. Every request is signed with AWS Signature Version 4 for `bedrock-agentcore`, with the credentials and region the AWS CLI uses. Tool names are `<target>___<operation>`. The targets are `undercover-app` and `undercover-context` |
| `UNDERCOVER_GATEWAY_URL` unset | The app is called directly with `UNDERCOVER_API_KEY`, as today. The context layer is `UNDERCOVER_CONTEXT`, or `http://127.0.0.1:8006/mcp` when that is unset, over MCP with no signature |

Both routes bind the same tools, with the same names and the same inputs. `agent/direct.py` is the direct route. `agent/gateway.py` is the Gateway route. The signer follows the notebook's `SigV4Auth`: an `httpx.Auth` that lets botocore sign the request. The Gateway is stateless, so each call opens its own session.

The MCP tools are async. The agent stays synchronous, including on Windows. A call runs on an event loop of its own, which is closed when the call returns, and that loop is not installed as the thread's loop. `asyncio.run` is not used. Mangum's Lambda tests keep the main thread's loop.

Bookkeeping stays on `backend()` and off both routes: starting a claim, activity, model calls, work times, releases, the security check's read of the claim and its referral, runs, versions and the improver. The agent's API document does not list them.

The model's tools fill in the claim id, the policy id and the customer id from the graph state. `get_claim`, `get_policy`, `get_claim_history` and `calculate_payout` take no id from the model. `calculate_payout` still takes the benefit, the lines and what others have paid.

`get_claim` returns one text on both routes: the claim as `claim_text` in `agent/screen.py` already gives it to the security check. The screen keeps reading the claim through `backend()`. The wrapper formats the app's payload with that same function, whether the payload arrived over HTTP or through the Gateway.

A tool the app or the context layer refuses comes back as a refusal that names the reason. It does not come back as a successful result. A refusal by the Gateway is an `McpError` whose message starts `Tool Execution Denied`. That refusal is written on the claim as the Gateway's, and the model receives it as a refusal, so the claim's work continues.

The payment uses the same route as the model's tools. When the Gateway refuses the payment, the graph records that refusal and calls a new bookkeeping operation. That operation needs the agent's key, it is not on the Gateway, and it only moves a claim that is approved, unpaid and in progress to waiting for sign-off. This is the path where the approval limit has been raised above the Gateway's $1,000 policy. The claim then waits as an over-limit approval does, and a handler's sign-off pays it. The claim stores that the Gateway was the reason, so the sign-off panel can say the Gateway refused the payment.

## Phase 1: Tools from the Gateway

Add `get_policy` and `get_claim_history` to the model's tools, and stop taking the claim id, the policy id or the customer id from the model on `get_claim`, `get_policy`, `get_claim_history` and `calculate_payout`. `list_sections` and `read_section` stay until phase 2, and they no longer take a claim id from the model. The graph's `pay` node calls the selected route. `record` stays a direct call.

The tool node treats a tool error as a refusal for the model. The Gateway's policy error is recorded on the claim before the model sees it.

Tests use stand-ins. They do not call AWS, the Gateway, a model or Supabase.

- [x] A stand-in Gateway names tools `undercover-app___get_claim`, `undercover-app___get_policy`, `undercover-app___get_claim_history`, `undercover-app___calculate_payout`, `undercover-app___pay_claim`, and the document tools. With `UNDERCOVER_GATEWAY_URL` set at graph build, the model's `get_claim` calls `undercover-app___get_claim` with the claim id from state, and the model schema for that tool has no id argument. `calculate_payout` sends the policy id from state. `pay` calls `undercover-app___pay_claim`.
- [x] With `UNDERCOVER_GATEWAY_URL` unset at graph build, the same tools call the app with the API key. `get_claim` returns the same text `claim_text` returns for that claim. A graph built after the variables are set sees them, and importing `agent.graph` does not read them.
- [x] An app refusal on each route is given to the model as a refusal that includes the reason. The tool result is not a success.
- [x] A Gateway `McpError` starting `Tool Execution Denied` on a model tool is stored on the claim as the Gateway's refusal, the model receives that refusal, and the graph can continue.
- [x] A Gateway refusal of the payment stores the refusal, leaves an approved unpaid in-progress claim waiting for sign-off, and a handler's sign-off then pays it. The new operation refuses a claim that is not approved, unpaid and in progress, and it is absent from `GET /api/agent/openapi.json`. The claim's payload tells the dashboard the Gateway was the reason.
- [x] The direct-route graph tests still decide, refuse and pay through the stub model, with no Gateway URL.
- [ ] With `npm run dev` running and no `UNDERCOVER_GATEWAY_URL`, `uv run -m agent CLM-1001` decides the claim.
- [x] `uv run pytest -q` passes.

## Phase 2: The context layer

`context/` becomes its own MCP server. The seven files stay data governance's. Their contents are not edited.

The server reads the files once, at import. Each markdown file's front matter is its source and its version, and it is not a section. Each document is split on `^## (\d+)\. (.+)$` into sections tagged with the document, the number and the title. Tools are read-only, with a one-line docstring and no optional inputs. The server speaks streamable HTTP at `/mcp`, stateless, with JSON responses.

| Tool | What it returns |
|---|---|
| `lookup_term(term)` | The definition and the wording sections, matching the term in any case. An unknown term returns the terms the glossary defines |
| `describe_fields(record)` | The data dictionary's fields for `claim`, `policy` or `previous_claim` |
| `get_plan(plan)` | Limits, waiting periods, deductible, the benefits the deductible applies to, and the add-ons, for `economy`, `premium` or `first` |
| `get_claim_rules()` | The claim rules |
| `search_reference_data(query)` | The facts that contain every word of the query, in any case, each with its topic |
| `search_documents(query)` | Sections whose heading or text contains the query, in any case, as the app's search does today |
| `read_section(document, number)` | One section. `document` is `policy_wording` or `claims_manual`, and `number` is the heading's number, as the notebook calls `claims_manual` section 14 |

Every answer names the file and that file's source: system, owner and review date. A document search names the file of each section.

On the laptop, `uv run -m context` serves `http://127.0.0.1:8006/mcp`. `npm run dev` starts it beside the backend, the agent's service and the dashboard. On Lambda, `context.server.handler` builds a fresh server for each Function URL event, because Mangum runs startup around every request and FastMCP's session manager runs once. Files are already loaded. The Lambda server sets `TransportSecuritySettings(enable_dns_rebinding_protection=False)` so the Function URL's host is accepted. The laptop server keeps the protection. The handler reads only its package, writes nothing, and needs no environment variables.

`pyproject.toml` gains a `context` group with exactly what that handler imports on Lambda: `mcp`, `mangum` and `pyyaml`. `npm run check` imports `context.server` with only that group, from a temporary directory, the way `check:server` imports `backend.main`. Ruff, pyright, pytest and coverage include `context/`.

Seeding loads plans, the deductible list and the add-ons from `context/plans.yaml` into the payout tables it fills from `data/plans.json` today. It loads the two documents from `context/policy_wording.md` and `context/claims_manual.md`, stores each version from the front matter, and stores the body without the front matter. `data/plans.json`, `data/policy_wording.md` and `data/claims_manual.md` stay in `data/` and are not read. The approval limit still comes from `data/company.json`. `pyyaml` joins the project dependencies and the `server` group, because the backend imports it while seeding. The app does not read `context/` when it is imported or while it serves a request. A decision's manual version comes from the documents table.

The app's `search_documents` and `read_section` routes go. `list_sections` stays for the dashboard's documents and is not a model tool. The agent's API document lists `get_claim`, `get_policy`, `get_claim_history`, `calculate_payout`, `record_decision` and `pay_claim`.

The model's document tools are the context layer's `search_documents` and `read_section`, through the same two route modules. On the Gateway they are `undercover-context___search_documents` and `undercover-context___read_section`. The other five context tools are on both routes the same way. When the claim agent loads a configuration, the instructions end with both document bodies from the documents table.

- [x] Tests call each context tool against the real files in `context/`. `lookup_term` for an unknown term returns the glossary's terms. `read_section` for a missing section is an error. A known term, a plan, the claim rules, a record's fields, a reference search and a document search each name their file and its system, owner and review date.
- [x] A test calls `context.server.handler` with Function URL events, with a Function URL's host, twice in one process: list the tools, then call one. Both succeed.
- [x] `npm run check` includes the context-group import, and that import passes.
- [x] After a seed, the Premium deductible is 50, the wording body contains `3. Trip Delay` and no front matter, and the manual's stored version is `2026.2`. The seed's file list does not include `data/plans.json`, `data/policy_wording.md` or `data/claims_manual.md`.
- [x] `GET /api/agent/openapi.json` lists exactly the six operations. `search_documents` and `read_section` are not among them.
- [x] The claim agent's loaded instructions end with the wording and the manual from the documents table.
- [x] A direct-route test, with a stand-in context server, calls `lookup_term` and gets the glossary answer. With `npm run dev` running and no `UNDERCOVER_GATEWAY_URL`, the agent's context tools answer from `http://127.0.0.1:8006/mcp`.
- [x] `uv run pytest -q` passes, and coverage of `context` stays at or above 80%.

## Phase 3: A complete decision record

Claims manual section 14: a record holds the decision, the payout, the calculation, the section, a reason, who or what made it, and when. A payout above $1,000 also holds who signed off and when. A decision with no reason is not yet made. Section 13 asks for the manual's version.

`calculate_payout` stores the latest calculation for the claim's current attempt. The wrapper sends the claim id. The stored value is the lines and the payout the operation returns. A new attempt does not reuse the previous attempt's calculation.

`record_decision` requires `decided_by`. The graph sets it. The model never sees it. The claim agent sends `UnderCover Agent` and the configuration version it is working on. The security check sends `Security check` for the referrals it records, which sit outside the versions.

The request checks answer 422, name section 14, and say what is missing. They run before the app looks at the claim, so any claim gets the same answer. They cover a blank reason, a blank section, a blank maker, an approval that pays nothing, and a decline or a referral that pays something. The messages are the app's own, because FastAPI would otherwise return Pydantic's list and those messages do not name section 14.

The calculation check is also a 422 that names section 14. An approval needs a calculation on file for this attempt, and the payout has to equal it. A decline or a referral stores no calculation. The record then holds the calculation, `decided_by`, `decided_at` and `manual_version`, named as the data dictionary names them. `decided_at` is when the app records it, in UTC. `manual_version` is the manual's version in the documents table. A handler's sign-off still adds who signed off and when.

The existing body fields stay `outcome`, `payout`, `explanation` and `policy_section`. The new request field is `decided_by`.

Suites that record an approval go through one helper each. The helper writes a matching calculation, then sends the maker. The recipe, for any claim: one `expense` line under `emergency_medical` for the payout plus that plan's deductible. A calculation of the payout alone comes out short by the deductible, which is why the line adds it back. Expected payouts stay as they are. Backend tests may insert the calculation row instead of calling the route. The security check's referral is a referral with payout 0, so it needs no calculation. The graph's `record` node sends the maker, and a section 14 refusal goes back to the model as the decision refusal already does.

- [x] A blank reason, a blank section, a blank maker, an approval with payout 0, and a decline or a referral with a payout are each 422, the body names section 14 and what is missing, and the claim is not read for those checks.
- [x] An approval with no calculation for this attempt is 422 and names section 14. An approval whose payout differs from the stored calculation is 422. A complete approval stores the calculation's lines and payout, `decided_by`, `decided_at` and `manual_version` `2026.2`.
- [x] A decline and a security-check referral store no calculation. The referral's maker is `Security check`. A second attempt does not accept the first attempt's calculation.
- [x] A handler's sign-off still records who signed off and when.
- [x] The backend tests, the agent tests and the end-to-end tests each use one helper for an approval. Their expected payouts are unchanged.
- [ ] After one `npm run seed`, `uv run -m agent CLM-1001` records a decision with a calculation, a maker, a time and manual version `2026.2`.
- [x] `uv run pytest -q` passes, and `npm run e2e` passes.

## Phase 4: Memory of each customer

When `UNDERCOVER_MEMORY_ID` is set at graph build, the graph uses that AgentCore Memory through `AgentCoreMemoryStore(memory_id=..., region_name=...)`. `memory_id` is keyword-only. The region is the AWS CLI's. Checkpoints stay on the Postgres saver, or the in-memory saver when `DATABASE_URL` is unset. `langgraph-checkpoint-aws` joins the project dependencies.

A node of its own, after a decision has been recorded, saves two events. The customer is the actor and the claim is the session. The customer's message is the claim: its summary, the benefit claimed, the date and place of the incident, and the items claimed. The agent's message is the decision with its payout, section and reason. The story and the documents stay on the claim. The node runs in code, not because the model chose it. A restart that has already passed the node does not save again.

Nothing is saved when the security check referred the claim, and nothing is saved for an evaluation's copy. When AgentCore cannot be reached, the node logs a warning and the decision stands.

`search_memory(query)` is described as searching what we remember about this claim's customer from their earlier claims. It searches only under `/customers/<this claim's customer>`. It returns each memory's text and leaves out the summary of the claim being worked, which lives under that claim's session. The tool is bound only when memory is on and the claim is not an evaluation copy. The graph build sees the claim and decides. Evaluations do not depend on memory. Claim history in the app is still what counts for repeat claims.

When a search cannot reach AgentCore, the model gets the error as a refusal.

`backend/instructions_claim.md` names what the agent works from: the context layer's definitions, plans, rules, reference data and documents, and its memory of the customer. The file stays in its current voice. The improver's sentence that lists the claim agent's tools names the context lookups and the memory search.

- [x] With a stand-in store, a recorded decision writes the customer's message and the agent's message, with the customer as the actor and the claim as the session. The story and the documents are not in either message.
- [x] A security-check referral writes nothing. An evaluation copy writes nothing. With `UNDERCOVER_MEMORY_ID` unset, the graph has no `search_memory` tool and saves nothing.
- [x] A search is limited to that customer. The current claim's summary is not returned. Another customer's memories are not returned. A store error on search is a refusal, and a store error on save leaves the decision in place.
- [x] An evaluation graph is built without the memory tool.
- [ ] With `npm run dev` running and no `UNDERCOVER_MEMORY_ID`, `uv run -m agent CLM-1002` decides the claim and the tool list has no memory tool.
- [x] `uv run pytest -q` passes.

## Phase 5: Every step on the claim page

The claim page shows the work as it happens. Each kind is its own in the activity the app stores, in the agent's recording, and in `dashboard/src/types.ts`. A step still has the sentence the list shows. The kind and its fields sit beside it.

| Kind | What it holds |
|---|---|
| Tool call | The tool name: `undercover-context___lookup_term` on the Gateway route, the agent's own name on the direct route. The model names its own tools, and the agent maps them |
| Lookup | What was looked up, and the file with its system, owner and review date. This replaces the old "read a section" lines for context lookups |
| Memory search | The query and the texts it found |
| Memory save | What was saved |
| Refusal | The section 14 refusal and the agent's next attempt, and anything the Gateway refused, labeled as the Gateway's |

The Context used panel replaces a sections list. It shows each context lookup once, grouped by file, with that file's source. The decision panel shows the record from phase 3: the outcome, the payout, the section, the reason, the calculation line by line, who decided and when, the manual's version, and the sign-off when there is one. When the claim is waiting because the Gateway refused the payment, the panel says the Gateway refused the payment. When it is waiting because the payout is over the approval limit, it keeps the sentence it has now.

The page follows `docs/BRAND.md`. Refusals use Raspberry and white text so they stand apart. Words stay plain. Money stays in US dollars with cents.

`docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/CODE_STANDARDS.md`, `docs/STATUS.md` and `data/README.md` are updated in this phase, before the live checks. The deployment section gains the context package and the agent's settings:

- The context package is `context/` without its tests, with the `context` group's packages for Linux and Python 3.12. The handler is `context.server.handler`, behind a Function URL with `AWS_IAM` auth, with no environment variables.
- The app's package is unchanged. It reads `context/` only while seeding. The manual's version comes from the documents table.
- The agent's settings are `UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_CONTEXT` and `UNDERCOVER_MEMORY_ID`. The AWS credentials and region come from the AWS CLI whenever the Gateway URL or the memory id is set.

`docs/CODE_STANDARDS.md` says the model's tools and the payment reach the app and the context layer through `agent/direct.py` or `agent/gateway.py`, one module for the route in use, and that bookkeeping stays on `backend()` in `agent/tools.py`.

- [x] Vitest covers a tool call, a lookup, a memory search, a memory save and a refusal. The refusal is visibly distinct. Context used groups two lookups from one file and one from another, and shows each file's system, owner and review date. The decision panel shows the calculation line by line, the maker, the time and the manual version.
- [x] Vitest covers the sign-off sentence for a Gateway refusal and the existing sentence for a payout over the limit.
- [x] A direct-route graph test records a context lookup with its file and source. A Gateway-route test records the tool under its Gateway name and records a Gateway refusal as the Gateway's.
- [x] `docs/SPEC.md` describes the context layer, the memory and the complete decision record. `docs/TECH_STACK.md` describes the two routes, the context service and the deployment settings. `docs/PROCESS.md` says `npm run dev` starts the context layer and `npm run check` imports the `context` group. `docs/CODE_STANDARDS.md` names the two route modules. `data/README.md` says seeding reads the plans and the two documents from `context/`, and that the copies in `data/` remain. `docs/STATUS.md` says how to run the context layer.
- [x] `npm run check` passes with `.env` moved out of the way, then moved back.

## Live checks

These run after phase 5 is committed, on one `npm run seed`, with `npm run dev` running, `UNDERCOVER_GATEWAY_URL` unset and `UNDERCOVER_MEMORY_ID` unset. The model is the default. They are not part of `npm run check`. The Playwright MCP server is how the claim pages are checked. The spend is reported in `docs/STATUS.md`.

- [ ] `uv run -m agent CLM-1005` decides that claim. `uv run -m agent CLM-1006` decides that claim.
- [ ] A dispatch at N=25 works the rest of the queue. No claim is decided twice.
- [ ] An evaluation of the evaluation set's five tiny claims finishes and is scored.
- [ ] Signed in as Dana Whitfield, CLM-1005 and CLM-1006 each show the tool calls, the lookups with where each came from, the Context used panel and the decision with its calculation.
- [ ] The spend of the two claims, the dispatch and the tiny evaluation is written into `docs/STATUS.md`.
