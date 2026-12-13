"""The claim agent's tools, its model and tracing, all through the backend."""

from __future__ import annotations

import json
import os
from contextvars import ContextVar
from typing import Annotated, Any, Literal

import httpx
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException, tool
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from langgraph.prebuilt import InjectedState
from pydantic import BaseModel, Field, SecretStr

from agent.claim_text import claim_text
from agent.client import backend as open_backend
from agent.gateway import GatewayDenied
from agent.memory import search_customer
from agent.routing import active_route

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openai/gpt-6-luna"
run_tag: ContextVar[str] = ContextVar("run_tag", default="")


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return open_backend()


def _money(amount: float) -> str:
    return f"${amount:,.2f}"


def _stage(claim_id: str, message: str) -> None:
    print(f"{claim_id}: {message}", flush=True)


def _note(
    claim_id: str,
    message: str,
    kind: str | None = None,
    detail: dict | None = None,
) -> None:
    body: dict[str, Any] = {"message": message}
    if kind is not None:
        body["kind"] = kind
        body["detail"] = detail or {}
    with backend() as client:
        client.post(f"/api/claims/{claim_id}/activity", json=body)


def _published_name(target: str, operation: str) -> str:
    """The Gateway's tool name on that route, and the agent's own name otherwise."""
    if type(active_route()).__name__ == "GatewayRoute":
        return f"{target}___{operation}"
    return operation


def _call(claim_id: str, target: str, operation: str, arguments: dict) -> str:
    """Call the active route. A Gateway refusal is recorded and returned as one."""
    try:
        result = active_route().call(target, operation, arguments)
    except GatewayDenied as exc:
        _note(
            claim_id,
            f"The Gateway refused the call: {exc}",
            "refusal",
            {"gateway": True},
        )
        raise ToolException(f"The Gateway refused that call: {exc}") from exc
    _note(
        claim_id,
        f"Called {_published_name(target, operation)}.",
        "tool",
        {"tool": _published_name(target, operation)},
    )
    return result


@tool
def get_claim(claim_id: Annotated[str, InjectedState("claim_id")]) -> str:
    """Read the claim, the customer's policy and claim history."""
    raw = _call(claim_id, "undercover-app", "get_claim", {"claim_id": claim_id})
    _note(claim_id, "Read the claim, the policy, and the claim history")
    _stage(claim_id, "read the claim")
    return claim_text(json.loads(raw))


@tool
def get_policy(
    policy_id: Annotated[str, InjectedState("policy_id")],
    claim_id: Annotated[str, InjectedState("claim_id")],
) -> str:
    """Read the customer's policy."""
    raw = _call(claim_id, "undercover-app", "get_policy", {"policy_id": policy_id})
    _note(claim_id, "Read the policy.")
    return raw


@tool
def get_claim_history(
    claim_id: Annotated[str, InjectedState("claim_id")],
) -> str:
    """Read the customer's earlier claims."""
    return _call(
        claim_id, "undercover-app", "get_claim_history", {"claim_id": claim_id}
    )


def _lookup_steps(operation: str, arguments: dict, raw: str) -> list[dict]:
    payload = json.loads(raw)
    found = payload["sections"] if operation == "search_documents" else [payload]
    steps = []
    for item in found:
        if "file" not in item:
            continue
        source = item["source"]
        subject = (
            item.get("heading")
            or arguments.get("term")
            or arguments.get("plan")
            or arguments.get("record")
            or arguments.get("query")
            or operation
        )
        steps.append(
            {
                "message": f"Looked up {subject} in {item['file']}.",
                "detail": {
                    "subject": subject,
                    "file": item["file"],
                    "system": source["system"],
                    "owner": source["owner"],
                    "reviewed": source["reviewed"],
                },
            }
        )
    return steps


def _context(claim_id: str, operation: str, arguments: dict) -> str:
    raw = _call(claim_id, "undercover-context", operation, arguments)
    for step in _lookup_steps(operation, arguments, raw):
        _note(claim_id, step["message"], "lookup", step["detail"])
    return raw


@tool
def lookup_term(term: str, claim_id: Annotated[str, InjectedState("claim_id")]) -> str:
    """Look up a term in the glossary."""
    return _context(claim_id, "lookup_term", {"term": term})


@tool
def describe_fields(
    record: Literal["claim", "policy", "previous_claim"],
    claim_id: Annotated[str, InjectedState("claim_id")],
) -> str:
    """Read the data dictionary's fields for a claim, a policy or a previous claim."""
    return _context(claim_id, "describe_fields", {"record": record})


@tool
def get_plan(
    plan: Literal["economy", "premium", "first"],
    claim_id: Annotated[str, InjectedState("claim_id")],
) -> str:
    """Read one plan's limits, waiting periods, deductible and add-ons."""
    return _context(claim_id, "get_plan", {"plan": plan})


@tool
def get_claim_rules(claim_id: Annotated[str, InjectedState("claim_id")]) -> str:
    """Read the claim rules."""
    return _context(claim_id, "get_claim_rules", {})


@tool
def search_reference_data(
    query: str, claim_id: Annotated[str, InjectedState("claim_id")]
) -> str:
    """Search the reference facts for every word of a query."""
    return _context(claim_id, "search_reference_data", {"query": query})


@tool
def search_documents(
    query: str, claim_id: Annotated[str, InjectedState("claim_id")]
) -> str:
    """Search the policy wording and the claims manual."""
    return _context(claim_id, "search_documents", {"query": query})


@tool
def read_section(
    document: Literal["policy_wording", "claims_manual"],
    number: int,
    claim_id: Annotated[str, InjectedState("claim_id")],
) -> str:
    """Read one numbered section of the policy wording or the claims manual."""
    raw = _context(claim_id, "read_section", {"document": document, "number": number})
    _stage(claim_id, f"read {document} {number}")
    return raw


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str = Field(description="What the item or expense is")
    amount: float = Field(
        description="The total claimed for the line in US dollars, before any limits"
    )
    quantity: int = Field(
        description="How many separate items the line holds, such as 3 for three "
        "shirts. A pair or a set is one item"
    )
    kind: Literal[
        "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
    ] = Field(
        description=(
            "item: a belonging, or a pair or set that counts as one item. "
            "electronics: only a phone, tablet, laptop, camera or its lens, e-reader "
            "or smartwatch; any other device is an item. "
            "cash: cash that was lost or stolen. "
            "expense: any other cost with a receipt, such as a medical bill, a meal, "
            "a taxi, a fee or a prepaid trip cost. "
            "hotel: a hotel during a trip delay. "
            "meals_without_receipts: meals during a trip delay with no receipts."
        )
    )
    nights: int = Field(description="For a hotel, the number of nights, otherwise 0")
    hours: float = Field(
        description="For meals without receipts, the length of the delay in hours, "
        "otherwise 0"
    )


Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]


@tool(parse_docstring=True)
def calculate_payout(
    benefit: Benefit,
    lines: list[Line],
    paid_by_others: float,
    claim_id: Annotated[str, InjectedState("claim_id")],
    policy_id: Annotated[str, InjectedState("policy_id")],
) -> str:
    """Work out the payout on an approved claim with UnderCover's payout rules.

    Args:
        benefit: The benefit the claim is paid under
        lines: The covered items and expenses, one for each line of the claim,
            with any excluded ones left out. A pair or a set counts as one item
        paid_by_others: Anything a carrier, hotel or other party has paid or
            refunded for the same loss, or 0
    """
    payload = {
        "claim_id": claim_id,
        "policy_id": policy_id,
        "benefit": benefit,
        "lines": [Line.model_validate(line).model_dump() for line in lines],
        "paid_by_others": paid_by_others,
    }
    raw = _call(claim_id, "undercover-app", "calculate_payout", payload)
    payout = json.loads(raw)
    _note(claim_id, f"Worked out the payout: {_money(payout['payout'])}")
    _stage(claim_id, f"payout {payout['payout']}")
    return raw


@tool
def search_memory(
    query: str,
    claim_id: Annotated[str, InjectedState("claim_id")],
    customer_id: Annotated[str, InjectedState("customer_id")],
) -> str:
    """Search what we remember about this claim's customer from earlier claims."""
    store = active_route().store
    try:
        found = search_customer(store, customer_id, claim_id, query)
    except Exception as exc:  # noqa: BLE001 - a store error is a refusal
        raise ToolException(f"Memory could not be searched: {exc}") from exc
    _note(
        claim_id,
        f"Searched memory: {query}",
        "memory_search",
        {"query": query, "texts": found},
    )
    return json.dumps(found)


CLAIM_TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    lookup_term,
    describe_fields,
    get_plan,
    get_claim_rules,
    search_reference_data,
    search_documents,
    read_section,
    calculate_payout,
]


def tracing(claim_id: str, thread_id: str, run_id: str = "") -> RunnableConfig:
    """Return the run config that traces one claim's thread in Langfuse."""
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        metadata: dict[str, Any] = {"langfuse_session_id": f"{claim_id}-{thread_id}"}
        tags = [run_id] if run_id else []
        extra = run_tag.get()
        if extra:
            tags.append(extra)
        if tags:
            metadata["langfuse_tags"] = tags
        config["callbacks"] = [CallbackHandler()]
        config["metadata"] = metadata
    return config


def model_name() -> str | None:
    """The one place MODEL_NAME is read. Empty is the same as unset."""
    return os.getenv("MODEL_NAME") or None


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or GPT-6 Luna by default."""
    name = model_name()
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
        max_completion_tokens=4096,
        timeout=120,
    )
