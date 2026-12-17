"""The Copilot's tools, each as the signed-in handler."""

from __future__ import annotations

import json
import time
from typing import Any, Literal

from langchain_core.tools import tool
from langgraph.prebuilt import ToolRuntime

from agent import copilot_api, routing

RESULT_LIMIT = 4000
STRAIGHT_THROUGH = 0.7
WAIT_STATUSES = {"finished", "stopped"}


def _token(runtime: ToolRuntime) -> str:
    ctx = runtime.context
    if isinstance(ctx, dict):
        return str(ctx["token"])
    token = getattr(ctx, "token", None)
    if not token:
        raise copilot_api.CopilotAuthError()
    return str(token)


def _ids(runtime: ToolRuntime) -> tuple[str, str, str]:
    state = runtime.state
    return str(state["conversation_id"]), str(state["turn_id"]), _token(runtime)


def _trim(result: Any) -> str:
    text = result if isinstance(result, str) else json.dumps(result)
    return text[:RESULT_LIMIT]


def _step(runtime: ToolRuntime, name: str, category: str, input_text: str, work):
    conversation_id, turn_id, token = _ids(runtime)
    step_id = copilot_api.start_step(
        conversation_id,
        token,
        {
            "turn_id": turn_id,
            "name": name,
            "category": category,
            "input": input_text,
        },
    )
    try:
        result = work()
    except copilot_api.CopilotApiError as exc:
        copilot_api.finish_step(conversation_id, token, step_id, "failed", exc.detail)
        return exc.detail
    except Exception as exc:
        copilot_api.finish_step(conversation_id, token, step_id, "failed", str(exc))
        raise
    text = _trim(result)
    copilot_api.finish_step(conversation_id, token, step_id, "done", text)
    return text


def _get(runtime: ToolRuntime, path: str) -> Any:
    return copilot_api.get(path, _token(runtime))


def _post(runtime: ToolRuntime, path: str, body: dict[str, Any] | None = None) -> Any:
    return copilot_api.post(path, _token(runtime), body)


def _context(operation: str, arguments: dict[str, Any]) -> str:
    return routing.active_route().call("undercover-context", operation, arguments)


def _lookup(runtime: ToolRuntime, name: str, category: str, hint: str, path: str):
    return _step(runtime, name, category, hint, lambda: _get(runtime, path))


def _context_lookup(runtime: ToolRuntime, name: str, hint: str, op: str, args: dict):
    return _step(runtime, name, "context", hint, lambda: _context(op, args))


@tool
def get_claim(claim_id: str, runtime: ToolRuntime) -> str:
    """Read one claim, its policy, decision and history."""
    return _lookup(runtime, "get_claim", "claims", claim_id, f"/api/claims/{claim_id}")


@tool
def list_claims(runtime: ToolRuntime) -> str:
    """Read the claims queue."""
    return _lookup(runtime, "list_claims", "claims", "", "/api/claims")


@tool
def list_activity(claim_id: str, runtime: ToolRuntime) -> str:
    """Read the agent's steps on a claim."""
    path = f"/api/claims/{claim_id}/activity"
    return _lookup(runtime, "list_activity", "claims", claim_id, path)


@tool
def get_policy(policy_id: str, runtime: ToolRuntime) -> str:
    """Read one policy with its plan and limits."""
    path = f"/api/policies/{policy_id}"
    return _lookup(runtime, "get_policy", "records", policy_id, path)


@tool
def get_customer(customer_id: str, runtime: ToolRuntime) -> str:
    """Read a customer, their policies, earlier claims and queue claims."""
    path = f"/api/customers/{customer_id}"
    return _lookup(runtime, "get_customer", "records", customer_id, path)


@tool
def find_customer(name: str, runtime: ToolRuntime) -> str:
    """Find customers by name."""
    return _step(
        runtime,
        "find_customer",
        "records",
        name,
        lambda: _post(runtime, "/api/customers/search", {"name": name}),
    )


@tool
def get_current_dispatch(runtime: ToolRuntime) -> str:
    """Read the latest dispatch and what needs a handler."""

    def work() -> Any:
        current = _get(runtime, "/api/dispatches/current")
        run_id = current.get("run_id")
        if not run_id:
            return current
        run = _get(runtime, f"/api/runs/{run_id}")
        current["needs_handler"] = run.get("needs_handler")
        return current

    return _step(runtime, "get_current_dispatch", "agent", "", work)


@tool
def get_run(run_id: str, runtime: ToolRuntime) -> str:
    """Read one run a handler may wait on, without labeled evaluation decisions."""
    return _lookup(runtime, "get_run", "agent", run_id, f"/api/runs/{run_id}")


@tool
def list_run_measures(runtime: ToolRuntime) -> str:
    """List evaluation runs newest first, measures only."""
    return _lookup(runtime, "list_run_measures", "agent", "", "/api/run-measures")


@tool
def get_settings(runtime: ToolRuntime) -> str:
    """Read Settings, including the approval limit and the accuracy objective."""
    return _lookup(runtime, "get_settings", "records", "", "/api/settings")


@tool
def over_limit_sign_offs(runtime: ToolRuntime) -> str:
    """How many over-limit payouts were paid, and how many have a handler's sign-off."""
    return _step(
        runtime,
        "over_limit_sign_offs",
        "records",
        "",
        lambda: _get(runtime, "/api/over-limit-sign-offs"),
    )


@tool
def lookup_term(term: str, runtime: ToolRuntime) -> str:
    """Look up a term in the glossary."""
    return _context_lookup(runtime, "lookup_term", term, "lookup_term", {"term": term})


@tool
def describe_fields(
    record: Literal["claim", "policy", "previous_claim"], runtime: ToolRuntime
) -> str:
    """Read the data dictionary's fields for a claim, a policy or a previous claim."""
    return _context_lookup(
        runtime, "describe_fields", record, "describe_fields", {"record": record}
    )


@tool
def get_plan(plan: Literal["economy", "premium", "first"], runtime: ToolRuntime) -> str:
    """Read one plan's limits, waiting periods, deductible and add-ons."""
    return _context_lookup(runtime, "get_plan", plan, "get_plan", {"plan": plan})


@tool
def get_claim_rules(runtime: ToolRuntime) -> str:
    """Read the claim rules."""
    return _context_lookup(runtime, "get_claim_rules", "", "get_claim_rules", {})


@tool
def lookup_reference(query: str, runtime: ToolRuntime) -> str:
    """Search the reference facts."""
    return _context_lookup(
        runtime, "lookup_reference", query, "search_reference_data", {"query": query}
    )


@tool
def read_wording(number: int, runtime: ToolRuntime) -> str:
    """Read one numbered section of the policy wording."""
    args = {"document": "policy_wording", "number": number}
    return _context_lookup(runtime, "read_wording", str(number), "read_section", args)


@tool
def read_manual(number: int, runtime: ToolRuntime) -> str:
    """Read one numbered section of the claims manual."""
    args = {"document": "claims_manual", "number": number}
    return _context_lookup(runtime, "read_manual", str(number), "read_section", args)


@tool
def search_memory(query: str, runtime: ToolRuntime) -> str:
    """Search this handler's Copilot memory."""

    def work() -> str:
        store = runtime.store
        handler_id = str(runtime.state.get("handler_id") or "")
        if store is None or not handler_id:
            return "[]"
        found = []
        for kind in ("preferences", "facts"):
            found.extend(store.search(("handlers", handler_id, kind), query=query))
        return json.dumps([getattr(item, "value", item) for item in found])

    return _step(runtime, "search_memory", "memory", query, work)


@tool
def start_dispatch(runtime: ToolRuntime, n: int = 0) -> str:
    """Start a dispatch. n is how many claim agents, or Settings when 0."""

    def work() -> Any:
        count = n
        if count <= 0:
            count = int(_get(runtime, "/api/settings")["agents_at_once"])
        try:
            return _post(runtime, "/api/dispatches", {"n": count})
        except copilot_api.CopilotApiError as exc:
            return {"refused": exc.detail}

    return _step(runtime, "start_dispatch", "action", str(n or ""), work)


@tool
def start_evaluation(
    set_name: Literal["queue", "held_out"],
    scope: Literal["all", "tiny"],
    runtime: ToolRuntime,
    n: int = 0,
) -> str:
    """Start an evaluation on a labeled set."""

    def work() -> Any:
        count = n
        if count <= 0:
            count = int(_get(runtime, "/api/settings")["agents_at_once"])
        body = {"n": count, "set_name": set_name, "scope": scope}
        try:
            return _post(runtime, "/api/evaluations", body)
        except copilot_api.CopilotApiError as exc:
            return {"refused": exc.detail}

    return _step(runtime, "start_evaluation", "action", f"{set_name} {scope}", work)


def wait_for_run_tool(poll_interval: float, time_limit: float):
    """Build wait_for_run. Tests pass a shorter interval and time limit."""

    @tool
    def wait_for_run(run_id: str, runtime: ToolRuntime) -> str:
        """Wait until that run is finished or stopped, or the time limit passes."""
        conversation_id, turn_id, token = _ids(runtime)
        step_id = copilot_api.start_step(
            conversation_id,
            token,
            {
                "turn_id": turn_id,
                "name": "wait_for_run",
                "category": "agent",
                "input": run_id,
            },
        )
        deadline = time.monotonic() + time_limit
        try:
            while True:
                saved = copilot_api.get(f"/api/runs/{run_id}", token)
                if saved.get("status") in WAIT_STATUSES:
                    copilot_api.finish_step(
                        conversation_id, token, step_id, "done", _trim(saved)
                    )
                    return _trim(saved)
                if time.monotonic() >= deadline:
                    message = "The work is still going."
                    copilot_api.finish_step(
                        conversation_id, token, step_id, "done", message
                    )
                    return message
                time.sleep(poll_interval)
        except Exception as exc:
            copilot_api.finish_step(conversation_id, token, step_id, "failed", str(exc))
            raise

    return wait_for_run


@tool
def send_back(claim_id: str, note: str, runtime: ToolRuntime) -> str:
    """Send a held decision back with a note."""
    return _step(
        runtime,
        "send_back",
        "action",
        claim_id,
        lambda: _post(runtime, f"/api/claims/{claim_id}/send-back", {"note": note}),
    )


@tool
def request_sign_off(claim_id: str, runtime: ToolRuntime) -> str:
    """Pause for a handler confirmation before signing off. It does not pay."""
    conversation_id, turn_id, token = _ids(runtime)

    def work() -> Any:
        me = copilot_api.get_me(token)
        claim = _get(runtime, f"/api/claims/{claim_id}")
        if claim.get("status") != "waiting_for_sign_off":
            return "This claim is not waiting for sign-off."
        if not me.get("can_approve_over_limit"):
            return "You can't sign off a payout over the limit."
        decision = claim.get("decision") or {}
        return {
            "pause": True,
            "claim_id": claim_id,
            "tool_call_id": runtime.tool_call_id,
            "customer_name": claim.get("customer_name") or "",
            "amount": float(decision.get("payout") or 0),
            "reason": str(decision.get("explanation") or ""),
        }

    text = _step(runtime, "request_sign_off", "action", claim_id, work)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(payload, dict) or not payload.get("pause"):
        return text
    copilot_api.pause_turn(
        conversation_id,
        token,
        {
            "turn_id": turn_id,
            "claim_id": claim_id,
            "customer_name": payload.get("customer_name") or "",
            "amount": float(payload.get("amount") or 0),
            "reason": str(payload.get("reason") or ""),
        },
    )
    return text


@tool
def pilot_criteria(runtime: ToolRuntime, run_id: str = "") -> str:
    """The three success criteria, from the run, Settings and over-limit sign-offs."""

    def work() -> Any:
        settings = _get(runtime, "/api/settings")
        over = _get(runtime, "/api/over-limit-sign-offs")
        third = {
            "name": "over_limit_sign_offs",
            "target": "every payout over the limit has a sign-off",
            "paid": over["paid"],
            "signed_off": over["signed_off"],
            "met": over["paid"] == over["signed_off"],
        }
        report: dict[str, Any] = {"over_limit": third}
        if not run_id:
            return report
        try:
            run = _get(runtime, f"/api/runs/{run_id}")
        except copilot_api.CopilotApiError:
            return report
        if run.get("status") != "finished":
            return report
        floor = float(settings["accuracy_floor"])
        straight = float(run["straight_through"])
        accuracy = float(run["accuracy"])
        report["straight_through"] = {
            "target": STRAIGHT_THROUGH,
            "figure": straight,
            "met": straight >= STRAIGHT_THROUGH,
        }
        report["accuracy"] = {
            "target": floor,
            "figure": accuracy,
            "met": accuracy >= floor,
        }
        return report

    return _step(runtime, "pilot_criteria", "agent", run_id, work)


LOOKUP_TOOLS = [
    get_claim,
    list_claims,
    list_activity,
    get_policy,
    get_customer,
    find_customer,
    get_current_dispatch,
    get_run,
    list_run_measures,
    get_settings,
    over_limit_sign_offs,
    lookup_term,
    describe_fields,
    get_plan,
    get_claim_rules,
    lookup_reference,
    read_wording,
    read_manual,
]

ACTION_TOOLS = [
    start_dispatch,
    start_evaluation,
    send_back,
    request_sign_off,
    pilot_criteria,
]


def copilot_tools(
    poll_interval: float = 3.0, time_limit: float = 900.0, with_memory: bool = False
) -> list:
    """The Copilot's tools. Memory search is included only when memory is on."""
    waiter = wait_for_run_tool(poll_interval, time_limit)
    chosen = [*LOOKUP_TOOLS, *ACTION_TOOLS, waiter]
    if with_memory:
        chosen.append(search_memory)
    return chosen
