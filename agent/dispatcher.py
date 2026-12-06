"""A dispatcher with no model: one Send per claim, at most N at once."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict, cast

from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langgraph.errors import NodeError
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, Send

from agent import tools
from agent.graph import work_claim

FAST = RetryPolicy(
    max_attempts=3,
    initial_interval=0.5,
    retry_on=(ModelRateLimitError, ModelTimeoutError),
)


class DispatchState(TypedDict):
    """What the dispatcher keeps for one run."""

    run_id: str
    claims: list[str]
    busy: list[str]
    results: Annotated[list, operator.add]


def leave_in_progress(payload: dict[str, str], error: NodeError) -> dict[str, Any]:
    """Leave a claim that is still rate limited for the next dispatch."""
    del error
    return {"results": [{"claim_id": payload["claim_id"], "status": "in_progress"}]}


def build(harness, policy: RetryPolicy | None = None):
    """Build the dispatcher. The worker calls harness and nothing else of the agent."""

    def list_claims(state: DispatchState):
        """The claims to work, oldest submitted first, skipping one already resuming."""
        with tools.backend() as client:
            found = client.get(f"/api/runs/{state['run_id']}/claims").json()
            busy = set(state["busy"])
            chosen = [row["claim_id"] for row in found if row["claim_id"] not in busy]
            client.post(
                f"/api/runs/{state['run_id']}/claims",
                json={"claim_ids": chosen},
            ).raise_for_status()
        return {"claims": chosen}

    def fan_out(state: DispatchState):
        """Send each claim to a claim agent."""
        if not state["claims"]:
            return END
        return [
            Send("work_claim", {"claim_id": claim_id, "run_id": state["run_id"]})
            for claim_id in state["claims"]
        ]

    def worker(payload: dict[str, str]) -> dict[str, Any]:
        """Work one claim, and try a released claim once more."""
        claim_id = payload["claim_id"]
        if not _may_start(payload["run_id"], claim_id):
            return {"results": [{"claim_id": claim_id, "status": "waiting"}]}
        harness(claim_id, payload["run_id"])
        if _status(claim_id) == "waiting":
            harness(claim_id, payload["run_id"])
        return {"results": [{"claim_id": claim_id, "status": _status(claim_id)}]}

    builder = StateGraph(DispatchState)
    builder.add_node("list_claims", list_claims)
    builder.add_node(
        "work_claim",
        cast(Any, worker),
        retry_policy=policy or FAST,
        error_handler=cast(Any, leave_in_progress),
    )
    builder.add_edge(START, "list_claims")
    builder.add_conditional_edges("list_claims", fan_out, ["work_claim", END])
    builder.add_edge("work_claim", END)
    return builder.compile()


def dispatch(
    run_id: str,
    n: int,
    busy: list[str] | None = None,
    harness=None,
    policy: RetryPolicy | None = None,
) -> dict[str, Any]:
    """Work the run's claims with at most n claim agents at once."""
    compiled = build(harness or work_claim, policy)
    return _invoke(
        compiled,
        {"run_id": run_id, "claims": [], "busy": list(busy or []), "results": []},
        n,
    )


def _invoke(compiled, state: DispatchState, n: int) -> dict[str, Any]:
    """Run the dispatcher with at most n workers at once."""
    return compiled.invoke(state, {"max_concurrency": n})


def _may_start(run_id: str, claim_id: str) -> bool:
    """A round that has spent its limit starts no further claim."""
    with tools.backend() as client:
        response = client.post(
            f"/api/runs/{run_id}/start-claim",
            json={"claim_id": claim_id},
        )
    return response.is_success


def _status(claim_id: str) -> str:
    with tools.backend() as client:
        return str(client.get(f"/api/claims/{claim_id}").json()["status"])
