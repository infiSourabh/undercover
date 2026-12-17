# Process

`uv sync` and `npm install` at the repo root install everything, including a git pre-commit hook. `npm run dev` starts the backend, the agent (`agent.entrypoint:app` on http://127.0.0.1:8080), the Copilot (`agent.copilot:app` on http://127.0.0.1:8081), the context layer at http://127.0.0.1:8006 and the dashboard, passing `.env` to the backend, the agent and the Copilot. `npm run seed` resets the database named in `.env`, on Supabase when `DATABASE_URL` is set. A live run is a dispatch started from the dashboard, not `uv run -m agent 5`. `uv run -m agent CLM-1001` still works one claim. A live round is started from the Improvement page, two rounds after one seed, and it is not part of `npm run check`. Students with `MODEL_NAME` set do not run a round.

`npm run check` runs every check, including an import of the context dependency group:

- Python: ruff (lint and format), pyright, and pytest with 80% coverage
- TypeScript: ESLint, Prettier, tsc, and vitest with 80% coverage
- Playwright end-to-end tests, on ports 8001 and 5174 with a stand-in for the agent on 8003 and a stand-in for the Copilot on 8007, so they never reach the servers `npm run dev` starts
- A server-group import: `uv run --isolated --only-group server python -c "import backend.main"` from a temporary directory, so the import does not use the project environment and does not seed a database
- A context-group import: `uv run --isolated --only-group context python -c "import context.server"` the same way
- A runtime-group import: `uv run --isolated --only-group runtime python -c "import runtime.main; import runtime.copilot"` the same way

The checks never read `.env`: they run on SQLite and need no Supabase, Langfuse or OpenRouter.

The pre-commit hook runs the format, lint, type and unit test checks on every commit.

## Planning

When asked to plan, as in "Please plan the pilot", write the plan to `docs/PLAN.md` and write no code.

- Split the work into phases, usually 5 or 6, each building on the last.
- Give each phase detailed success criteria that you can verify yourself: tests that pass, commands and their output, API calls and their responses, and pages you check in the browser with the Playwright MCP server. Write each one as a checkbox.
- Then stop and wait until you are asked to implement the plan.

## Implementing

When asked to implement the plan, as in "Please implement the plan for the pilot", build every phase in order without stopping. For each phase:

1. Build it, with tests.
2. Check every success criterion and fix whatever fails.
3. Tick off its criteria in `docs/PLAN.md` and update `docs/STATUS.md`.
4. Commit. The pre-commit hook runs the checks; if it fails, fix the problem and commit again.

When the last phase is done, run `npm run check` and report the results.

## Rules

- Add tests with each change. Tests never call a model; use a stub model.
- Outside a plan, commit each change once you have checked it.
- Run `npm run check` before you hand work over.
- Never use `git commit --no-verify`.
- Never lower a threshold, turn off a rule or exclude a file to get a green run. If a rule looks wrong, stop and ask.
- Keep `docs/STATUS.md` up to date.
- Never push.
- Don't open `data/evals/` unless you're asked to.
- Everything must work on Windows: write `package.json` scripts as `uv run` commands or `.mjs` files.
