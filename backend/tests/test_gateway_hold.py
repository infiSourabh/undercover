"""The bookkeeping hold used when the Gateway refuses a payment."""

from fastapi.testclient import TestClient

from backend.tests.approvals import MAKER, approve
from backend.tests.test_decisions import APPROVE_1001


def test_hold_moves_an_approved_unpaid_claim(client):
    approve(client, "CLM-1001", APPROVE_1001)
    held = client.post("/api/claims/CLM-1001/gateway-hold")
    assert held.status_code == 200
    body = held.json()
    assert body["status"] == "waiting_for_sign_off"
    assert body["hold_reason"] == "gateway"
    assert body["payment"] is None


def test_hold_refuses_any_other_claim(client):
    waiting = client.post("/api/claims/CLM-1001/gateway-hold")
    assert waiting.status_code == 409
    client.post("/api/claims/CLM-1001/start", json={"thread_id": "thread-1"})
    started = client.post("/api/claims/CLM-1001/gateway-hold")
    assert started.status_code == 409
    client.post(
        "/api/claims/CLM-1002/decision",
        json={**APPROVE_1001, "outcome": "decline", "payout": 0, "decided_by": MAKER},
    )
    declined = client.post("/api/claims/CLM-1002/gateway-hold")
    assert declined.status_code == 409
    approve(client, "CLM-1003", {**APPROVE_1001, "payout": 100})
    client.post("/api/claims/CLM-1003/payment", json={"amount": 100})
    paid = client.post("/api/claims/CLM-1003/gateway-hold")
    assert paid.status_code == 409


def test_hold_is_absent_from_the_agent_document(client):
    document = client.get("/api/agent/openapi.json").json()
    ids = [
        operation["operationId"]
        for item in document["paths"].values()
        for operation in item.values()
    ]
    assert "hold_for_gateway" not in ids


def test_hold_needs_the_agent_key(anon, undercover_api_key):
    missing = anon.post("/api/claims/CLM-1001/gateway-hold")
    assert missing.status_code == 401
    allowed = TestClient(anon.app, headers={"X-API-Key": undercover_api_key})
    approve(allowed, "CLM-1001", APPROVE_1001)
    held = allowed.post("/api/claims/CLM-1001/gateway-hold")
    assert held.status_code == 200
