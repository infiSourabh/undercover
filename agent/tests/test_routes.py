"""Both routes: the Gateway stand-in and the app called directly."""

import importlib
import json
import os

from langchain_core.messages import AIMessage
from langchain_core.tools import ToolException

from agent import graph, tools
from agent.claim_text import claim_text
from agent.direct import DirectRoute
from agent.gateway import GatewayRoute, denied
from agent.routing import bound
from agent.tests.conftest import calculation, call, decision, stub


def _tool(tool_name: str, **args) -> tuple[str, bool]:
    tool = tools.CLAIM_TOOLS[[item.name for item in tools.CLAIM_TOOLS].index(tool_name)]
    try:
        content = tool.invoke(
            {
                **args,
                "claim_id": "CLM-1001",
                "policy_id": "POL-2001",
                "customer_id": "CUS-3001",
            }
        )
    except ToolException as exc:
        return graph.refusal(exc), True
    return str(content), False


def test_import_does_not_read_the_route_settings(monkeypatch):
    seen: list[str] = []
    real = os.getenv

    def spy(key, default=None):
        if key in {
            "UNDERCOVER_GATEWAY_URL",
            "UNDERCOVER_CONTEXT",
            "UNDERCOVER_MEMORY_ID",
        }:
            seen.append(key)
        return real(key, default)

    monkeypatch.setattr(os, "getenv", spy)
    importlib.reload(graph)
    assert seen == []


def test_the_graph_reads_the_route_when_it_is_built(backend, saver, monkeypatch):
    monkeypatch.delenv("UNDERCOVER_GATEWAY_URL", raising=False)
    first = graph.claim_graph(stub())
    assert isinstance(bound(first), DirectRoute)
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", "https://gateway.example/mcp")
    second = graph.claim_graph(stub())
    route = bound(second)
    assert isinstance(route, GatewayRoute)
    assert route.url == "https://gateway.example/mcp"


def test_get_claim_text_matches_the_security_check(backend):
    text, refused = _tool("get_claim")
    claim = backend.get("/api/claims/CLM-1001").json()
    assert not refused
    assert text == claim_text(claim)
    assert "claim_id" not in tools.get_claim.args
    assert "claim_id" not in tools.calculate_payout.args
    assert "policy_id" not in tools.calculate_payout.args


def test_direct_route_reads_the_glossary(backend):
    text, refused = _tool("lookup_term", term="unattended")
    assert not refused
    assert "Unattended" in text
    assert "glossary.yaml" in text


def test_direct_route_refusal_is_not_a_success(backend):
    text, refused = _tool("read_section", document="policy_wording", number=99)
    assert refused
    assert "not found" in text
    assert "refused" in text.lower()


def test_gateway_tools_use_gateway_names(backend, saver, monkeypatch):
    seen: list[tuple[str, dict]] = []

    def invoke(url, name, arguments):
        seen.append((name, arguments))
        if name == "undercover-app___get_claim":
            claim = backend.get(f"/api/claims/{arguments['claim_id']}").json()
            return json.dumps(claim)
        if name == "undercover-app___calculate_payout":
            response = backend.post("/api/payouts", json=arguments)
            assert response.status_code == 200, response.text
            return response.text
        if name == "undercover-app___pay_claim":
            backend.post(
                f"/api/claims/{arguments['claim_id']}/payment",
                json={"amount": arguments["amount"]},
            )
            return "{}"
        if name == "undercover-context___read_section":
            raise ToolException("Section 99 not found in policy_wording.")
        raise AssertionError(name)

    monkeypatch.setattr("agent.gateway.invoke_tool", invoke)
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", "https://gateway.example/mcp")
    graph.work(
        "CLM-1001",
        stub(
            call("get_claim"),
            calculation(420),
            AIMessage(content="Approve, 420."),
            decision("approve", 420),
        ),
    )
    names = [name for name, _arguments in seen]
    assert names[0] == "undercover-app___get_claim"
    assert seen[0][1] == {"claim_id": "CLM-1001"}
    assert names[1] == "undercover-app___calculate_payout"
    assert seen[1][1]["policy_id"] == "POL-2001"
    assert seen[1][1]["claim_id"] == "CLM-1001"
    assert "claim_id" not in tools.calculate_payout.args
    assert names[2] == "undercover-app___pay_claim"
    assert backend.get("/api/claims/CLM-1001").json()["status"] == "decided"


def test_gateway_tool_refusal_is_recorded_and_work_continues(
    backend, saver, monkeypatch
):
    def invoke(url, name, arguments):
        if name == "undercover-context___read_section":
            raise denied("Tool Execution Denied: hidden section")
        if name == "undercover-context___lookup_term":
            return '{"term": "Carrier"}'
        raise ToolException("Section missing.")

    monkeypatch.setattr("agent.gateway.invoke_tool", invoke)
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", "https://gateway.example/mcp")
    line, _todo = graph.work(
        "CLM-1003",
        stub(
            call("read_section", document="policy_wording", number=3),
            call("lookup_term", term="Carrier"),
            AIMessage(content="Decline."),
            decision("decline", 0),
        ),
    )
    assert line == "CLM-1003 decline $0.00"
    messages = [
        row["message"] for row in backend.get("/api/claims/CLM-1003/activity").json()
    ]
    assert any(row.startswith("The Gateway refused the call:") for row in messages)
    recorded = backend.get("/api/claims/CLM-1003/activity").json()
    tool = next(row for row in recorded if row["kind"] == "tool")
    assert tool["detail"]["tool"] == "undercover-context___lookup_term"
    refusal = next(row for row in recorded if row["kind"] == "refusal")
    assert refusal["detail"]["gateway"] is True
    state = graph.claim_graph(stub()).get_state(
        {
            "configurable": {
                "thread_id": backend.get("/api/claims/CLM-1003").json()["thread_id"]
            }
        }
    )
    errors = [
        item
        for item in state.values["messages"]
        if getattr(item, "status", None) == "error"
    ]
    assert errors
    assert "Gateway refused" in errors[0].content


def test_gateway_payment_refusal_waits_for_sign_off(backend, saver, monkeypatch):
    def invoke(url, name, arguments):
        if name == "undercover-app___calculate_payout":
            response = backend.post("/api/payouts", json=arguments)
            assert response.status_code == 200, response.text
            return response.text
        raise denied("Tool Execution Denied: payment over 1000")

    monkeypatch.setattr("agent.gateway.invoke_tool", invoke)
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", "https://gateway.example/mcp")
    line, _todo = graph.work(
        "CLM-1001",
        stub(
            calculation(420),
            AIMessage(content="Approve, 420."),
            decision("approve", 420),
        ),
    )
    assert line.endswith("waiting for a handler's sign-off")
    claim = backend.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "waiting_for_sign_off"
    assert claim["hold_reason"] == "gateway"
    assert claim["payment"] is None
    paused = graph.claim_graph(stub()).get_state(
        {"configurable": {"thread_id": claim["thread_id"]}}
    )
    assert paused.interrupts
    messages = [
        row["message"] for row in backend.get("/api/claims/CLM-1001/activity").json()
    ]
    assert any("Gateway refused the payment" in row for row in messages)
    signed = backend.post("/api/claims/CLM-1001/sign-off")
    assert signed.status_code == 200
    assert signed.json()["status"] == "decided"
    assert signed.json()["payment"]["amount"] == 420


def test_app_refusal_on_the_gateway_is_not_a_success(backend, saver, monkeypatch):
    def invoke(url, name, arguments):
        raise ToolException("Policy POL-2001 not found.")

    monkeypatch.setattr("agent.gateway.invoke_tool", invoke)
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", "https://gateway.example/mcp")
    graph.work(
        "CLM-1004",
        stub(
            call("get_policy"),
            AIMessage(content="Decline."),
            decision("decline", 0),
        ),
    )
    state = graph.claim_graph(stub()).get_state(
        {
            "configurable": {
                "thread_id": backend.get("/api/claims/CLM-1004").json()["thread_id"]
            }
        }
    )
    errors = [
        item
        for item in state.values["messages"]
        if getattr(item, "status", None) == "error"
    ]
    assert errors
    assert "not found" in errors[0].content
    assert errors[0].status == "error"


def test_a_policy_error_starts_with_the_gateway_words():
    assert str(denied("Tool Execution Denied: no")).startswith("Tool Execution Denied")
