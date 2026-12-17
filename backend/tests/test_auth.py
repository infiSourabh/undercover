"""Sign-in on the actions a handler takes."""

from backend.tests.approvals import approve
from backend.tests.test_decisions import APPROVE_1002

MARCUS = "marcus.oyelaran@undercover.example"


def test_a_bad_token_is_refused(anon, client):
    approve(client, "CLM-1002", APPROVE_1002)
    refused = anon.post(
        "/api/claims/CLM-1002/sign-off",
        headers={"Authorization": "Bearer not-a-token"},
    )
    assert refused.status_code == 401
    assert client.get("/api/claims/CLM-1002").json()["sign_off"] is None


def test_sign_off_refused_without_a_valid_sign_in(anon, client, token_for):
    approve(client, "CLM-1002", APPROVE_1002)
    missing = anon.post("/api/claims/CLM-1002/sign-off")
    assert missing.status_code == 401
    unknown = anon.post(
        "/api/claims/CLM-1002/sign-off",
        headers={"Authorization": f"Bearer {token_for('nobody@undercover.example')}"},
    )
    assert unknown.status_code == 401
    assert client.get("/api/claims/CLM-1002").json()["sign_off"] is None


def test_marcus_cannot_sign_off_over_the_limit(anon, client, token_for):
    approve(client, "CLM-1002", APPROVE_1002)
    refused = anon.post(
        "/api/claims/CLM-1002/sign-off",
        headers={"Authorization": f"Bearer {token_for(MARCUS)}"},
    )
    assert refused.status_code == 403
    assert "can't sign off a payout over the limit" in refused.json()["detail"]
    assert client.get("/api/claims/CLM-1002").json()["sign_off"] is None


def test_dana_signs_off_and_the_payment_records_her(client):
    approve(client, "CLM-1002", APPROVE_1002)
    signed = client.post("/api/claims/CLM-1002/sign-off")
    assert signed.status_code == 200
    assert signed.json()["sign_off"]["handler_name"] == "Dana Whitfield"
    assert signed.json()["payment"]["amount"] == 1150
    assert signed.json()["payment"]["signed_off_by"] == "HND-01"


def test_dispatch_and_evaluation_need_a_handler(anon, client, monkeypatch):
    calls: list[str] = []

    def fake_ask(path: str, body: dict) -> dict:
        calls.append(path)
        return {"accepted": True, "run_id": "run-stub"}

    monkeypatch.setattr("backend.main.ask_agent", fake_ask)
    assert anon.post("/api/dispatches", json={"n": 3}).status_code == 401
    assert (
        anon.post(
            "/api/evaluations", json={"n": 5, "set_name": "held_out", "scope": "tiny"}
        ).status_code
        == 401
    )
    first = client.post("/api/dispatches", json={"n": 3})
    assert first.status_code == 202
    assert first.json() == {"status": "accepted", "run_id": "run-stub"}
    second = client.post(
        "/api/evaluations", json={"n": 5, "set_name": "held_out", "scope": "tiny"}
    )
    assert second.status_code == 202
    assert second.json() == {"status": "accepted", "run_id": "run-stub"}
    assert calls == ["/dispatches", "/evaluations"]


def test_a_run_needs_the_key_not_a_sign_in(anon, undercover_api_key):
    body = {
        "kind": "dispatch",
        "n": 3,
        "set_name": "",
        "scope": "",
        "model": "openai/gpt-6-luna",
        "reasoning": "low",
    }
    assert anon.post("/api/runs", json=body).status_code == 401
    created = anon.post(
        "/api/runs", json=body, headers={"X-API-Key": undercover_api_key}
    )
    assert created.status_code == 200
    assert created.json()["run_id"]
