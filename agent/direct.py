"""The direct route: the app with the API key, and later the context layer."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import ToolException
from langchain_mcp_adapters.client import MultiServerMCPClient

from agent import client
from agent.gateway import run_sync, tool_text


async def _acontext(url: str, name: str, arguments: dict) -> str:
    mcp = MultiServerMCPClient(
        {"context": {"transport": "streamable_http", "url": url}},
        handle_tool_errors=False,
    )
    selected = {tool.name: tool for tool in await mcp.get_tools()}
    return tool_text(await selected[name].ainvoke(arguments))


def invoke_context(url: str, name: str, arguments: dict) -> str:
    """Call one context tool with no signature. Tests replace this with a stand-in."""
    return run_sync(_acontext(url, name, arguments))


class DirectRoute:
    """Call the app over HTTP. Bookkeeping stays on the agent's own client."""

    def __init__(self, context_url: str, memory_id: str, store: Any = None) -> None:
        self.context_url = context_url
        self.memory_id = memory_id
        self.store = store
        self.model_tools: list = []

    def call(self, target: str, operation: str, arguments: dict) -> str:
        """Call one app or context operation. A refusal raises ToolException."""
        if target == "undercover-context":
            return invoke_context(self.context_url, operation, arguments)
        if target != "undercover-app":
            raise ToolException(f"The direct route has no {target} tools.")
        handler = getattr(self, operation, None)
        if handler is None:
            raise ToolException(f"Unknown operation {operation}.")
        return handler(arguments)

    def get_claim(self, arguments: dict) -> str:
        """Return the claim payload as JSON."""
        claim_id = arguments["claim_id"]
        return json.dumps(self._request("GET", f"/api/claims/{claim_id}"))

    def get_policy(self, arguments: dict) -> str:
        """Return the policy payload as JSON."""
        policy_id = arguments["policy_id"]
        return json.dumps(self._request("GET", f"/api/policies/{policy_id}"))

    def get_claim_history(self, arguments: dict) -> str:
        """Return the customer's earlier claims as JSON."""
        claim_id = arguments["claim_id"]
        return json.dumps(self._request("GET", f"/api/claims/{claim_id}/history"))

    def calculate_payout(self, arguments: dict) -> str:
        """Work out a payout and return the calculation as JSON."""
        body = {
            "claim_id": arguments.get("claim_id", ""),
            "policy_id": arguments["policy_id"],
            "benefit": arguments["benefit"],
            "lines": arguments["lines"],
            "paid_by_others": arguments["paid_by_others"],
        }
        return json.dumps(self._request("POST", "/api/payouts", body))

    def pay_claim(self, arguments: dict) -> str:
        """Pay an approved claim."""
        claim_id = arguments["claim_id"]
        body = {"amount": arguments["amount"]}
        path = f"/api/claims/{claim_id}/payment"
        return json.dumps(self._request("POST", path, body))

    def _request(self, method: str, path: str, body: dict | None = None) -> Any:
        with client.backend() as http:
            response = http.request(method, path, json=body)
        if response.is_error:
            detail = response.json()["detail"]
            text = detail if isinstance(detail, str) else str(detail)
            raise ToolException(text)
        return response.json()
