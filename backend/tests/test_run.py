import logging

import httpx

from backend import agent_service
from backend.tests.approvals import approve
from backend.tests.test_decisions import APPROVE_1001, APPROVE_1002


def _accepted(url: str, calls: list[str], **kwargs: object) -> httpx.Response:
    del kwargs
    calls.append(url)
    return httpx.Response(200, json={"accepted": True})


def test_sign_off_pays_and_asks_the_agent_to_resume(monkeypatch, client):
    calls: list[str] = []
    monkeypatch.setattr(
        agent_service.httpx,
        "post",
        lambda url, **kwargs: _accepted(url, calls, **kwargs),
    )
    approve(client, "CLM-1002", APPROVE_1002)
    signed = client.post("/api/claims/CLM-1002/sign-off")
    assert calls == ["http://127.0.0.1:9/invocations"]
    claim = signed.json()
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 1150
    assert claim["sign_off"]["handler_id"] == "HND-01"
    again = client.post("/api/claims/CLM-1002/sign-off")
    assert again.status_code == 409
    still = client.get("/api/claims/CLM-1002").json()
    assert still["payment"]["paid_at"] == claim["payment"]["paid_at"]


def test_sign_off_stands_when_the_agent_cannot_be_reached(monkeypatch, client, caplog):
    def down(url, **kwargs):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(agent_service.httpx, "post", down)
    approve(client, "CLM-1002", APPROVE_1002)
    with caplog.at_level(logging.WARNING):
        signed = client.post("/api/claims/CLM-1002/sign-off")
    assert signed.status_code == 200
    assert signed.json()["payment"]["amount"] == 1150
    assert "could not be reached" in caplog.text.lower()


def test_run_asks_the_agent(monkeypatch, client):
    posted: list[str] = []
    monkeypatch.delenv("UNDERCOVER_AGENT")
    monkeypatch.setattr(
        agent_service.httpx,
        "post",
        lambda url, **kwargs: _accepted(url, posted, **kwargs),
    )
    response = client.post("/api/claims/CLM-1001/run", json={"thread_id": "t"})
    assert response.json() == {"status": "in_progress"}
    assert posted == ["http://127.0.0.1:8080/invocations"]


def test_run_when_the_agent_is_down(monkeypatch, client):
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:9")
    response = client.post("/api/claims/CLM-1001/run", json={"thread_id": "t"})
    assert response.status_code == 503


def test_run_on_decided_claim_rejected(client):
    approve(client, "CLM-1001", APPROVE_1001)
    client.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    response = client.post("/api/claims/CLM-1001/run", json={"thread_id": "t"})
    assert response.status_code == 409


def test_run_missing_claim(client):
    response = client.post("/api/claims/CLM-9999/run", json={"thread_id": "t"})
    assert response.status_code == 404
