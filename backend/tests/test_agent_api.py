"""The claim agent's six operations, and the routes behind them."""

from fastapi.testclient import TestClient

from conftest import DANA

AGENT_IDS = [
    "get_claim",
    "get_policy",
    "get_claim_history",
    "calculate_payout",
    "record_decision",
    "pay_claim",
]

DESCRIPTIONS = {
    "get_claim": "Return one claim in full.",
    "get_policy": "Return one policy with its plan, limits and add-ons.",
    "get_claim_history": "Return the customer's earlier claims.",
    "calculate_payout": (
        "Work out the payout on an approved claim with UnderCover's payout rules."
    ),
    "record_decision": "Record the agent's decision on a claim.",
    "pay_claim": "Pay an approved claim when the payout rule allows it.",
}


def _operations(document: dict) -> dict[str, dict]:
    found = {}
    for item in document["paths"].values():
        for operation in item.values():
            if isinstance(operation, dict) and "operationId" in operation:
                found[operation["operationId"]] = operation
    return found


def test_the_agent_document_lists_six_operations(
    anon, app, client, token_for, undercover_api_key
):
    refused = anon.get("/api/agent/openapi.json")
    assert refused.status_code == 401
    with TestClient(
        app, headers={"Authorization": f"Bearer {token_for(DANA)}"}
    ) as signed_in:
        for response in (
            client.get("/api/agent/openapi.json"),
            signed_in.get("/api/agent/openapi.json"),
        ):
            document = response.json()
            assert response.status_code == 200
            assert "servers" not in document
            operations = _operations(document)
            assert set(operations) == set(AGENT_IDS)
            for operation_id, operation in operations.items():
                assert operation["description"] == DESCRIPTIONS[operation_id]
                names = {param["name"] for param in operation.get("parameters", [])}
                assert "X-API-Key" not in names
                assert "api_key" not in names
    payment = _operations(client.get("/api/agent/openapi.json").json())["pay_claim"]
    schema = payment["requestBody"]["content"]["application/json"]["schema"]
    assert schema["$ref"].endswith("/PaymentBody")
    body = client.get("/api/agent/openapi.json").json()["components"]["schemas"]
    assert set(body["PaymentBody"]["properties"]) == {"amount"}


def test_policy_and_history(client):
    policy = client.get("/api/policies/POL-2001")
    assert policy.status_code == 200
    assert policy.json()["plan_name"] == "UnderCover Premium"
    history = client.get("/api/claims/CLM-1001/history")
    assert history.status_code == 200
    assert any(row["claim_id"] == "CLM-0412" for row in history.json())
