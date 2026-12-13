"""What the agent remembers about a customer, when a memory id is set."""

from __future__ import annotations

import logging
from typing import Any

import boto3
from langchain_core.messages import AIMessage, HumanMessage
from langgraph_checkpoint_aws import AgentCoreMemoryStore

logger = logging.getLogger(__name__)


def open_store(memory_id: str):
    """The AgentCore memory for this id, in the AWS CLI's region."""
    region = boto3.Session().region_name or ""
    return AgentCoreMemoryStore(memory_id=memory_id, region_name=region)


def claim_note(claim: dict[str, Any]) -> str:
    """The claim as the customer would tell it, without the story or the documents."""
    items = claim["items"]
    names = []
    for item in items:
        if isinstance(item, dict):
            names.append(str(item.get("description", item)))
        else:
            names.append(str(item))
    return "\n".join(
        [
            claim["summary"],
            f"Benefit: {claim['claim_type']}",
            f"Incident date: {claim['incident_date']}",
            f"Incident place: {claim['incident_location']}",
            f"Items: {', '.join(names)}",
        ]
    )


def decision_note(decision: dict[str, Any]) -> str:
    """The decision, its payout, the section and the reason."""
    return "\n".join(
        [
            f"Decision: {decision['outcome']}",
            f"Payout: {decision['payout']}",
            f"Section: {decision['policy_section']}",
            f"Reason: {decision['explanation']}",
        ]
    )


def save_memory(store: Any, claim: dict[str, Any], decision: dict[str, Any]) -> None:
    """Save the customer's account of the claim and the agent's decision."""
    namespace = (claim["customer_id"], claim["claim_id"])
    store.put(namespace, "claim", {"message": HumanMessage(claim_note(claim))})
    store.put(namespace, "decision", {"message": AIMessage(decision_note(decision))})


def _text(item: Any) -> str:
    value = getattr(item, "value", item)
    if isinstance(value, dict):
        content = value.get("content", value.get("text", ""))
        return content if isinstance(content, str) else str(content)
    return str(value)


def _belongs_to_claim(item: Any, claim_id: str) -> bool:
    namespace = tuple(getattr(item, "namespace", ()) or ())
    if claim_id in namespace:
        return True
    value = getattr(item, "value", {})
    names = value.get("namespaces", []) if isinstance(value, dict) else []
    return any(claim_id in str(name) for name in names)


def _other_customer(item: Any, customer_id: str) -> bool:
    namespace = tuple(getattr(item, "namespace", ()) or ())
    if not namespace:
        return False
    if namespace[0] == "customers":
        return namespace[1:2] != (customer_id,)
    return namespace[0] != customer_id


def search_customer(
    store: Any, customer_id: str, claim_id: str, query: str
) -> list[str]:
    """Memories under this customer, without the claim being worked."""
    found = store.search(("customers", customer_id), query=query)
    return [
        _text(item)
        for item in found
        if _text(item)
        and not _other_customer(item, customer_id)
        and not _belongs_to_claim(item, claim_id)
    ]
