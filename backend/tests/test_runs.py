from sqlalchemy import update

from backend.db import claims
from backend.runs import failure_count
from backend.tests.approvals import MAKER, approve
from backend.tests.test_decisions import APPROVE_1001

RUN_IDS = {
    "create_run",
    "list_run_claims",
    "add_run_claims",
    "release_claim",
    "get_run",
    "list_run_measures",
}

DISPATCH = {
    "kind": "dispatch",
    "n": 3,
    "set_name": "",
    "scope": "",
    "model": "openai/gpt-6-luna",
    "reasoning": "low",
}


def test_create_run(client):
    response = client.post("/api/runs", json=DISPATCH)
    assert response.status_code == 200
    run = response.json()
    assert run["kind"] == "dispatch"
    assert run["n"] == 3
    assert run["status"] == "running"
    assert run["claim_ids"] == []


def test_run_claims_are_oldest_waiting_and_in_progress(client, engine):
    with engine.begin() as conn:
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1001")
            .values(status="in_progress")
        )
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1002")
            .values(status="waiting_for_sign_off")
        )
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1003")
            .values(status="left_for_handler")
        )
        conn.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1004")
            .values(status="decided")
        )
    run_id = client.post("/api/runs", json=DISPATCH).json()["run_id"]
    found = client.get(f"/api/runs/{run_id}/claims").json()
    ids = [row["claim_id"] for row in found]
    queue = client.get("/api/claims").json()
    expected = [
        row["claim_id"]
        for row in sorted(
            (row for row in queue if row["status"] in {"waiting", "in_progress"}),
            key=lambda row: (row["submitted_on"], row["claim_id"]),
        )
    ]
    assert ids == expected
    assert "CLM-1002" not in ids
    assert "CLM-1003" not in ids
    assert "CLM-1004" not in ids
    stored = client.post(
        f"/api/runs/{run_id}/claims", json={"claim_ids": ["CLM-1001", "CLM-1005"]}
    )
    assert stored.json()["claim_ids"] == ["CLM-1001", "CLM-1005"]


def test_release_counts_failures(client, engine):
    first = client.post("/api/claims/CLM-1003/release", json={"result": "retry"})
    assert first.status_code == 200
    assert client.get("/api/claims/CLM-1003").json()["status"] == "waiting"
    assert failure_count(engine, "CLM-1003") == 1
    second = client.post("/api/claims/CLM-1003/release", json={"result": "handler"})
    assert second.status_code == 200
    assert client.get("/api/claims/CLM-1003").json()["status"] == "left_for_handler"
    assert failure_count(engine, "CLM-1003") == 2


def test_second_decision_and_release_are_rejected(client):
    approve(client, "CLM-1001", APPROVE_1001)
    again = client.post(
        "/api/claims/CLM-1001/decision",
        json={**APPROVE_1001, "payout": 400, "decided_by": MAKER},
    )
    assert again.status_code == 409
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["decision"]["payout"] == 420
    assert claim["status"] == "in_progress"
    released = client.post("/api/claims/CLM-1001/release", json={"result": "retry"})
    assert released.status_code == 409
    assert client.get("/api/claims/CLM-1001").json()["status"] == "in_progress"


def test_run_routes_are_required(client):
    spec = client.get("/openapi.json").json()
    ids = {
        operation["operationId"]
        for item in spec["paths"].values()
        for operation in item.values()
        if isinstance(operation, dict) and "operationId" in operation
    }
    assert ids >= RUN_IDS
    for path, item in spec["paths"].items():
        if "/runs" not in path and not path.endswith("/release"):
            continue
        for operation in item.values():
            if not isinstance(operation, dict):
                continue
            for param in operation.get("parameters", []):
                assert param["required"] is True
            if "requestBody" in operation:
                assert operation["requestBody"]["required"] is True
