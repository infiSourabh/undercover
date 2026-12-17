# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.
7. One client for each caller. The claim agent reaches the backend only through `agent/tools.py`. Bookkeeping stays on `backend()` there. The direct route lives in `agent/direct.py` and the Gateway route in `agent/gateway.py`. The improver reaches the backend only through `agent/improver_api.py`. The Copilot reaches the backend only through `agent/copilot_api.py`, with the handler's sign-in. The dashboard reaches Supabase Auth only through `dashboard/src/auth.ts`.

10. One way to reach each service. The dispatcher calls the claim agent only through `work_claim`. The backend calls the agent only through `backend/agent_service.py`. The agent is the AgentCore app in `agent/entrypoint.py`, on port 8080. The backend calls the Copilot only through `backend/copilot_service.py`. The Copilot is the AgentCore app in `agent/copilot.py`, on port 8081. The handler's sign-in is graph context, not checkpoint config. `npm run check` imports both runtimes with only the runtime dependency group. The dashboard calls the agent only through the backend.

13. The run a claim belongs to is passed on the graph state. It is not a context variable or a global. The improver's round is the thread id on its checkpointer config, not a global.

14. Instructions are a goal and the rules that bind. They are not a numbered list of steps. A recipe stored as data may be a list of steps.
