# Status

The claims platform has durable state: the database is on Supabase, the claim agent is a LangGraph graph that saves every step, waits for a handler's sign-off and carries on after a restart.

## Running it

`npm run dev` starts the backend (http://localhost:8000), the agent's service (http://127.0.0.1:8002) and the dashboard (http://localhost:5173), with `.env`. `npm run seed` resets the queue in the database named in `.env`, and forgets the agent's saved threads. `uv run -m agent` first carries on any claim that was stopped or signed off while the agent was away, then works every waiting claim; `uv run -m agent 5` caps a run at five, and `uv run -m agent CLM-1001` works that claim. If the last queue run was stopped, the next run finishes it instead of starting a new one. `npm run check` runs the full suite on SQLite, without `.env`.

## Built so far

- `backend/`: SQLAlchemy Core on SQLite, or on Supabase in the `undercover` schema when `DATABASE_URL` is set, seeded from `data/`. Queue, claim, wording and manual sections, instructions and handler routes. `POST /api/payouts` applies UnderCover's payout rules with the approval limit from the company settings. A run stores a cap, a to-do list and a summary. `start_claim` begins a fresh attempt with a new thread and counts it. Releasing an undecided claim sends it back to the queue, or leaves it for a handler after a second failure. A repeat of a recorded decision or payment returns the claim; a different decision is refused. A payment over $1,000 is blocked until a handler signs off. A sign-off records the handler and the time, sets the claim in progress and asks the agent's service to carry on; the sign-off stands if the agent can't be reached. A payment records who signed off and when.
- `agent/`: the claim graph (agent, tools, decide, record, sign-off and pay nodes) with the Postgres checkpointer, the `calculate_payout` tool, the queue agent on `create_agent`, and the agent's service. A claim stopped partway carries on from its last saved step on the same thread, without a new attempt. A claim that fails with an error goes back in the queue and starts afresh on a new thread. Each claim's thread is one Langfuse session, `<claim>-<thread>`. The default model is `openai/gpt-6-luna` at low reasoning effort, or `MODEL_NAME` when that is set, which runs with no reasoning effort. Each model reply records its tokens and cost, and each stretch of working time is recorded without the wait for a sign-off. A shell `MODEL_NAME` wins over `.env`.
- `dashboard/`: queue with the current run's to-do list, claim page with the decision, its basis and the agent's steps, who signed off and when, and when the claim was paid. Paying is the agent's step, so there is no Pay button. Instructions page, read only. Light and dark surfaces from the brand.
- `e2e/`: Playwright covers the queue, a claim, an agent payment, a sign-off reaching the agent's service (a stand-in on port 8003), the to-do list, instructions and dark mode.

Decisions follow the policy wording and the claims manual. The wording wins if they disagree. The agent does not see `data/evals/`. There is no sign-in, no real payments and no customer messages. Rejecting a held payout comes later.

## Still to check live

The build passes `npm run check`. On Supabase, a live run decided and paid two claims before OpenRouter's free daily limit stopped it. The live sign-off on the dashboard, the kill-and-carry-on run and the Langfuse sessions before and after a sign-off are still to be checked with model quota; see the end of `docs/PLAN_DURABLE.md`.
