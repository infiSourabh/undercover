from backend import agent_service, main
from backend.tests.test_decisions import APPROVE_1001, APPROVE_1002


def test_sign_off_tells_the_agent_after_it_is_saved(monkeypatch, client):
    calls: list[tuple[str, str]] = []

    def fake_notify(claim_id: str) -> None:
        claim = client.get(f"/api/claims/{claim_id}").json()
        calls.append((claim_id, claim["sign_off"]["handler_id"]))

    monkeypatch.setattr(main, "notify_agent", fake_notify)
    client.post("/api/claims/CLM-1002/decision", json=APPROVE_1002)
    client.post("/api/claims/CLM-1002/sign-off", json={"handler_id": "HND-01"})
    assert calls == [("CLM-1002", "HND-01")]


def test_sign_off_stands_when_the_agent_is_down(monkeypatch, client):
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:9")
    client.post("/api/claims/CLM-1002/decision", json=APPROVE_1002)
    response = client.post(
        "/api/claims/CLM-1002/sign-off", json={"handler_id": "HND-01"}
    )
    assert response.status_code == 200
    claim = client.get("/api/claims/CLM-1002").json()
    assert claim["status"] == "in_progress"
    assert claim["sign_off"]["handler_id"] == "HND-01"
    assert claim["payment"] is None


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
