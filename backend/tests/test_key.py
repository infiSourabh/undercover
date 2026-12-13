"""The agent's key, and the reads a handler can open without it."""

from fastapi.testclient import TestClient

from backend.tests.approvals import approve, store_calculation, with_maker
from backend.tests.test_decisions import APPROVE_1001, APPROVE_1002
from conftest import DANA


def test_a_decision_needs_the_right_key(anon, client, undercover_api_key):
    missing = anon.post("/api/claims/CLM-1001/decision", json=APPROVE_1001)
    assert missing.status_code == 401
    assert client.get("/api/claims/CLM-1001").json()["decision"] is None
    wrong = anon.post(
        "/api/claims/CLM-1001/decision",
        json=APPROVE_1001,
        headers={"X-API-Key": "not-the-key"},
    )
    assert wrong.status_code == 401
    short = anon.post(
        "/api/claims/CLM-1001/decision",
        json=APPROVE_1001,
        headers={"X-API-Key": undercover_api_key + "x"},
    )
    assert short.status_code == 401
    store_calculation(client, "CLM-1001", APPROVE_1001["payout"])
    recorded = anon.post(
        "/api/claims/CLM-1001/decision",
        json=with_maker(APPROVE_1001),
        headers={"X-API-Key": undercover_api_key},
    )
    assert recorded.status_code == 200
    assert recorded.json()["decision"]["outcome"] == "approve"
    assert client.get("/api/claims/CLM-1001").json()["decision"]["payout"] == 420


def test_a_shared_read_accepts_the_key_or_a_handler(
    anon, app, token_for, undercover_api_key
):
    with_key = anon.get("/api/claims", headers={"X-API-Key": undercover_api_key})
    assert with_key.status_code == 200
    assert with_key.json()[0]["claim_id"] == "CLM-1001"
    signed_in = TestClient(app, headers={"Authorization": f"Bearer {token_for(DANA)}"})
    assert signed_in.get("/api/claims").status_code == 200
    neither = anon.get("/api/claims")
    assert neither.status_code == 401
    assert neither.json()["detail"] == "Sign in to continue."


def test_a_handler_action_rejects_the_key_alone(anon, client, undercover_api_key):
    approve(client, "CLM-1002", APPROVE_1002)
    headers = {"X-API-Key": undercover_api_key}
    signed = anon.post("/api/claims/CLM-1002/sign-off", headers=headers)
    assert signed.status_code == 401
    assert client.get("/api/claims/CLM-1002").json()["sign_off"] is None
    started = anon.post("/api/dispatches", json={"n": 3}, headers=headers)
    assert started.status_code == 401


def test_the_backend_starts_without_a_key(anon, app, token_for, monkeypatch):
    monkeypatch.delenv("UNDERCOVER_API_KEY", raising=False)
    assert anon.get("/api/health").json() == {"status": "ok"}
    signed_in = TestClient(app, headers={"Authorization": f"Bearer {token_for(DANA)}"})
    assert signed_in.get("/api/claims").status_code == 200
    refused = anon.post(
        "/api/claims/CLM-1001/decision",
        json=APPROVE_1001,
        headers={"X-API-Key": "a-key-that-is-long-enough-for-compare"},
    )
    assert refused.status_code == 401
