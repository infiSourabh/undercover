from backend import agent_service
from backend.tests.test_decisions import APPROVE_1001, APPROVE_1002


def test_sign_off_pays_without_calling_the_agent(monkeypatch, client):
    calls: list[str] = []
    monkeypatch.setattr(
        agent_service.httpx, "post", lambda url, timeout: calls.append(url)
    )
    client.post("/api/claims/CLM-1002/decision", json=APPROVE_1002)
    signed = client.post("/api/claims/CLM-1002/sign-off")
    assert calls == []
    claim = signed.json()
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 1150
    assert claim["sign_off"]["handler_id"] == "HND-01"
    again = client.post("/api/claims/CLM-1002/sign-off")
    assert again.status_code == 409
    still = client.get("/api/claims/CLM-1002").json()
    assert still["payment"]["paid_at"] == claim["payment"]["paid_at"]


def test_run_asks_the_agent(monkeypatch, client):
    posted: list[str] = []
    monkeypatch.delenv("UNDERCOVER_AGENT")
    monkeypatch.setattr(
        agent_service.httpx, "post", lambda url, timeout: posted.append(url)
    )
    response = client.post("/api/claims/CLM-1001/run", json={"thread_id": "t"})
    assert response.json() == {"status": "in_progress"}
    assert posted == ["http://127.0.0.1:8002/claims/CLM-1001/run"]


def test_run_when_the_agent_is_down(monkeypatch, client):
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:9")
    response = client.post("/api/claims/CLM-1001/run", json={"thread_id": "t"})
    assert response.status_code == 503


def test_run_on_decided_claim_rejected(client):
    client.post("/api/claims/CLM-1001/decision", json=APPROVE_1001)
    client.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    response = client.post("/api/claims/CLM-1001/run", json={"thread_id": "t"})
    assert response.status_code == 409


def test_run_missing_claim(client):
    response = client.post("/api/claims/CLM-9999/run", json={"thread_id": "t"})
    assert response.status_code == 404
