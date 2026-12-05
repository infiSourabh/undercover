# Status

The claims platform has durable state: the database is on Supabase, the claim agent is a LangGraph graph that saves every step, waits for a handler's sign-off and carries on after a restart.

## Running it

`npm run dev` starts the backend (http://localhost:8000), the agent's service (http://127.0.0.1:8002) and the dashboard (http://localhost:5173), with `.env`. `npm run seed` resets the queue in the database named in `.env`, and forgets the agent's saved threads. `uv run -m agent CLM-1001` works that claim. `uv run -m agent` and `uv run -m agent 5` print a usage line and exit. `npm run check` runs the full suite on SQLite, without `.env`.

## Built so far

- `backend/`: SQLAlchemy Core on SQLite, or on Supabase in the `undercover` schema when `DATABASE_URL` is set, seeded from `data/`. Queue, claim, wording and manual sections, instructions and handler routes. `POST /api/payouts` applies UnderCover's payout rules with the approval limit from the company settings. A run stores a dispatch or an evaluation: its kind, how many claims at once, the model and the claims it took. `start_claim` begins a fresh attempt with a new thread and counts it. Releasing an undecided claim sends it back to the queue, or leaves it for a handler after a second failure. A repeat of a recorded decision or payment returns the claim; a different decision is refused. A payment over $1,000 is blocked until a handler signs off. A sign-off records the handler and the time, sets the claim in progress and asks the agent's service to carry on; the sign-off stands if the agent can't be reached. A payment records who signed off and when. Each model reply's tokens and cost, and each stretch of working time, are stored on the claim.
- `agent/`: the claim graph (agent, tools, decide, record, sign-off and pay nodes) and a dispatcher with no model of its own. The dispatcher sends one claim to each worker, at most N at once, and the worker calls `work_claim`. Each claim keeps its own checkpointer: a new Postgres saver on a shared pool of 4 when `DATABASE_URL` is set, otherwise one in-memory saver. A rate limit or a timeout is retried on the same thread. Any other error sends the claim back to the queue, and a second one leaves it for a handler. A claim stopped partway carries on from its last saved step on the same thread, without a new attempt. Each claim's thread is one Langfuse session, `<claim>-<thread>`. The default model is `openai/gpt-6-luna` at low reasoning effort, or `MODEL_NAME` when that is set, which runs with no reasoning effort. A shell `MODEL_NAME` wins over `.env`. The agent's service still runs and resumes one claim.
- `dashboard/`: the queue, the claim page with the decision, its basis and the agent's steps, who signed off and when, and when the claim was paid. Paying is the agent's step, so there is no Pay button. The instructions page shows the claim agent's instructions, read only. Light and dark surfaces from the brand.
- `e2e/`: Playwright covers the queue, a claim, an agent payment, a sign-off reaching the agent's service (a stand-in on port 8003), instructions and dark mode.

Decisions follow the policy wording and the claims manual. The wording wins if they disagree. The agent does not see `data/evals/`. There is no sign-in, no real payments and no customer messages. Rejecting a held payout comes later.

## Still to check live

The build passes `npm run check`. On Supabase, a live run decided and paid two claims before OpenRouter's free daily limit stopped it. The live sign-off on the dashboard, the kill-and-carry-on run and the Langfuse sessions before and after a sign-off are still to be checked with model quota; see the end of `docs/PLAN_DURABLE.md`.
