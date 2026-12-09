"""The claim agent's tools, its model and tracing, all through the backend."""

from __future__ import annotations

import json
import os
from contextvars import ContextVar
from typing import Any, Literal
from urllib.parse import quote

import httpx
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from pydantic import BaseModel, Field, SecretStr

BACKEND_URL = "http://localhost:8000"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openai/gpt-6-luna"
run_tag: ContextVar[str] = ContextVar("run_tag", default="")


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    headers = {}
    key = os.getenv("UNDERCOVER_API_KEY", "")
    if key:
        headers["X-API-Key"] = key
    return httpx.Client(base_url=BACKEND_URL, timeout=60, headers=headers)


def _money(amount: float) -> str:
    return f"${amount:,.2f}"


def _stage(claim_id: str, message: str) -> None:
    print(f"{claim_id}: {message}", flush=True)


@tool
def get_claim(claim_id: str) -> str:
    """Read the claim, the customer's policy and claim history."""
    with backend() as client:
        response = client.get(f"/api/claims/{claim_id}")
        response.raise_for_status()
        client.post(
            f"/api/claims/{claim_id}/activity",
            json={"message": "Read the claim, the policy, and the claim history"},
        )
    _stage(claim_id, "read the claim")
    return json.dumps(response.json())


@tool
def list_sections(claim_id: str, name: str) -> str:
    """List the section headings of the policy wording or the claims manual."""
    with backend() as client:
        response = client.get(f"/api/documents/{name}/sections")
        response.raise_for_status()
    _stage(claim_id, f"list {name} sections")
    return json.dumps(response.json())


@tool
def read_section(claim_id: str, name: str, heading: str) -> str:
    """Read one section of the policy wording or the claims manual."""
    with backend() as client:
        response = client.get(f"/api/documents/{name}/sections/{quote(heading)}")
        response.raise_for_status()
        label = "policy wording" if name == "wording" else "claims manual"
        client.post(
            f"/api/claims/{claim_id}/activity",
            json={"message": f"Read {label}: {heading}"},
        )
    _stage(claim_id, f"read {name} {heading}")
    return response.json()["text"]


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
    claim_id: str,
    policy_id: str,
    benefit: Benefit,
    lines: list[Line],
    paid_by_others: float,
) -> str:
    """Work out the payout on an approved claim with UnderCover's payout rules.

    Args:
        claim_id: The claim's id
        policy_id: The customer's policy id
        benefit: The benefit the claim is paid under
        lines: The covered items and expenses, one for each line of the claim,
            with any excluded ones left out. A pair or a set counts as one item
        paid_by_others: Anything a carrier, hotel or other party has paid or
            refunded for the same loss, or 0
    """
    with backend() as client:
        response = client.post(
            "/api/payouts",
            json={
                "policy_id": policy_id,
                "benefit": benefit,
                "lines": [Line.model_validate(line).model_dump() for line in lines],
                "paid_by_others": paid_by_others,
            },
        )
        if response.is_error:
            return str(response.json()["detail"])
        payout = response.json()
        client.post(
            f"/api/claims/{claim_id}/activity",
            json={"message": f"Worked out the payout: {_money(payout['payout'])}"},
        )
    _stage(claim_id, f"payout {payout['payout']}")
    return json.dumps(payout)


CLAIM_TOOLS = [get_claim, list_sections, read_section, calculate_payout]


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
    )
