import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from agent import dispatcher, entrypoint, graph
from agent.tests.approvals import approve
from backend import agent_service
from backend.db import runs
from backend.runs import _saved_run
from backend.tests.test_decisions import APPROVE_1001, APPROVE_1002

DISPATCH = {
    "kind": "dispatch",
    "n": 3,
    "set_name": "",
    "scope": "",
    "model": "openai/gpt-6-luna",
    "reasoning": "low",
}
DECLINE = {
    "outcome": "decline",
    "payout": 0,
    "explanation": "Outside the cover.",
    "policy_section": "9. General exclusions",
    "decided_by": "UnderCover Agent, configuration 1",
}
REFER = {
    "outcome": "refer",
    "payout": 0,
    "explanation": "A handler should look at this.",
    "policy_section": "9. General exclusions",
    "decided_by": "UnderCover Agent, configuration 1",
}


def _path(url: str) -> str:
    return "/" + url.split("://", 1)[1].split("/", 1)[1]


def _agent() -> TestClient:
    """An agent that is already ready, so a nested call does not sweep."""
    entrypoint._ready["done"] = True
    entrypoint._turn["running"] = False
    entrypoint._turn["what"] = ""
    return TestClient(entrypoint.app)


def _forward(agent: TestClient):
    def forward(url, json=None, headers=None, timeout=None):
        del timeout
        return agent.post(_path(url), json=json, headers=headers)

    return forward


def _wait(client, status: str) -> dict:
    last = None
    for _ in range(100):
        response = client.get("/api/dispatches/current")
        if response.status_code == 200:
            last = response.json()
            if last["status"] == status:
                return last
        time.sleep(0.02)
    raise AssertionError(last)


def test_dispatch_when_the_agent_is_down(client, engine):
    response = client.post("/api/dispatches", json={"n": 3})
    assert response.status_code == 503
    assert response.json()["detail"] == "The agent isn't running."
    with engine.connect() as conn:
        count = conn.execute(select(func.count()).select_from(runs)).scalar()
    assert count == 0


def test_a_second_dispatch_waits_for_the_first(monkeypatch, backend, engine):
    monkeypatch.delenv("MODEL_NAME", raising=False)
    started = threading.Event()
    release = threading.Event()
    calls = {"n": 0}

    def fake(run_id, n, busy=None, harness=None, policy=None):
        del run_id, busy, harness, policy
        calls["n"] += 1
        assert n == 3
        if calls["n"] == 1:
            started.set()
            assert release.wait(5)

    monkeypatch.setattr(dispatcher, "dispatch", fake)
    agent = _agent()
    monkeypatch.setattr(agent_service.httpx, "post", _forward(agent))
    first = backend.post("/api/dispatches", json={"n": 3})
    assert first.status_code == 202
    assert started.wait(5)
    second = backend.post("/api/dispatches", json={"n": 3})
    assert second.status_code == 409
    assert second.json()["detail"] == "A dispatch is already going."
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(runs)).scalar() == 1
    running = backend.get("/api/dispatches/current").json()
    assert running["n"] == 3
    assert running["kind"] == "dispatch"
    assert running["reasoning"] == "low"
    assert running["status"] == "running"
    release.set()
    assert _wait(backend, "finished")["status"] == "finished"
    for _ in range(100):
        if not entrypoint._turn["running"]:
            break
        time.sleep(0.02)
    third = backend.post("/api/dispatches", json={"n": 3})
    assert third.status_code == 202
    for _ in range(100):
        if not entrypoint._turn["running"]:
            break
        time.sleep(0.02)
    assert entrypoint._turn["running"] is False


def test_an_approval_names_the_dispatch(monkeypatch, backend):
    started = threading.Event()
    release = threading.Event()

    def fake(run_id, n, busy=None, harness=None, policy=None):
        del run_id, n, busy, harness, policy
        started.set()
        assert release.wait(5)

    monkeypatch.setattr(dispatcher, "dispatch", fake)
    agent = _agent()
    monkeypatch.setattr(agent_service.httpx, "post", _forward(agent))
    round_id = backend.post("/api/rounds/record", json={"thread_id": "held"}).json()[
        "round_id"
    ]
    assert backend.post("/api/dispatches", json={"n": 3}).status_code == 202
    assert started.wait(5)
    refused = backend.post(f"/api/rounds/{round_id}/approve")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "A dispatch is already going."
    assert backend.get(f"/api/rounds/{round_id}").json()["decision"] == ""
    release.set()


def test_a_round_evaluation_does_not_take_the_lock(monkeypatch):
    def refuse(what: str) -> bool:
        del what
        raise AssertionError("the round's evaluation took the lock")

    monkeypatch.setattr(entrypoint, "_claim_turn", refuse)
    monkeypatch.setattr(dispatcher, "dispatch", lambda *args, **kwargs: None)
    entrypoint._turn["running"] = True
    entrypoint._turn["what"] = "round"
    entrypoint.run_round_evaluation("run-1", 25)
    assert entrypoint._turn["what"] == "round"
    entrypoint._turn["running"] = False
    entrypoint._turn["what"] = ""


def test_a_finished_dispatch_counts_what_happened(monkeypatch, backend):
    def fake(run_id, n, busy=None, harness=None, policy=None):
        del n, busy, harness, policy
        backend.post(
            f"/api/runs/{run_id}/claims",
            json={
                "claim_ids": [
                    "CLM-1001",
                    "CLM-1003",
                    "CLM-1004",
                    "CLM-1002",
                    "CLM-1005",
                ]
            },
        )
        approve(backend, "CLM-1001", APPROVE_1001)
        backend.post("/api/claims/CLM-1001/payment", json={"amount": 420})
        backend.post("/api/claims/CLM-1003/decision", json=DECLINE)
        backend.post("/api/claims/CLM-1004/decision", json=REFER)
        approve(backend, "CLM-1002", APPROVE_1002)
        backend.post("/api/claims/CLM-1005/start", json={"thread_id": "thread-5"})
        for claim_id, cost in (("CLM-1001", 0.1), ("CLM-1005", 0.2)):
            backend.post(
                f"/api/claims/{claim_id}/usage",
                json={
                    "run_id": run_id,
                    "prompt_tokens": 10,
                    "completion_tokens": 4,
                    "cost": cost,
                },
            )

    monkeypatch.setattr(dispatcher, "dispatch", fake)
    agent = _agent()
    monkeypatch.setattr(agent_service.httpx, "post", _forward(agent))
    assert backend.post("/api/dispatches", json={"n": 5}).status_code == 202
    current = _wait(backend, "finished")
    assert current["approved"] == 1
    assert current["declined"] == 1
    assert current["referred"] == 1
    assert current["waiting_for_sign_off"] == [{"claim_id": "CLM-1002", "payout": 1150}]
    assert current["still_in_progress"] == ["CLM-1005"]
    assert round(current["model_cost"], 2) == 0.3
    assert [row["claim_id"] for row in current["claims"]] == [
        "CLM-1001",
        "CLM-1003",
        "CLM-1004",
        "CLM-1002",
        "CLM-1005",
    ]


def test_restart_stops_a_running_dispatch(monkeypatch, backend, engine):
    monkeypatch.setattr(graph, "checkpointer", lambda: None)
    run_id = backend.post("/api/runs", json=DISPATCH).json()["run_id"]
    round_id = backend.post("/api/rounds/record", json={"thread_id": "left"}).json()[
        "round_id"
    ]
    entrypoint._ready["done"] = False
    agent = TestClient(entrypoint.app)
    health = agent.post("/invocations", json={"operation": "health"})
    assert health.json()["healthy"] is True
    assert _saved_run(engine, run_id)["status"] == "stopped"
    assert backend.get(f"/api/rounds/{round_id}").json()["status"] == "stopped"


def test_an_evaluation_is_stored_and_not_a_dispatch(monkeypatch, backend, engine):
    monkeypatch.delenv("MODEL_NAME", raising=False)
    seen: dict[str, str] = {}
    found: list[dict[str, str]] = []

    def fake(run_id, n, busy=None, harness=None, policy=None):
        del n, busy, harness, policy
        seen["run_id"] = run_id
        found.extend(backend.get(f"/api/runs/{run_id}/claims").json())

    monkeypatch.setattr(dispatcher, "dispatch", fake)
    agent = _agent()
    monkeypatch.setattr(agent_service.httpx, "post", _forward(agent))
    response = backend.post(
        "/api/evaluations",
        json={"n": 3, "set_name": "held_out", "scope": "tiny"},
    )
    assert response.status_code == 202
    for _ in range(100):
        if "run_id" in seen:
            break
        time.sleep(0.02)
    saved = _saved_run(engine, seen["run_id"])
    assert saved["kind"] == "evaluation"
    assert saved["set_name"] == "held_out"
    assert saved["scope"] == "tiny"
    assert saved["model"] == "openai/gpt-6-luna"
    assert saved["reasoning"] == "low"
    assert saved["configuration_version"] == 1
    assert backend.get("/api/dispatches/current").status_code == 404
    copy_ids = [row["claim_id"] for row in found]
    assert copy_ids == saved["claim_ids"]
    assert len(copy_ids) == 5
    assert all(claim_id.startswith("EV-") for claim_id in copy_ids)
    queue = {row["claim_id"] for row in backend.get("/api/claims").json()}
    assert queue.isdisjoint(copy_ids)
    source = Path(entrypoint.__file__).read_text(encoding="utf-8")
    assert "handler_decisions" not in source
    assert "evals" not in source


def test_a_named_model_is_stored_as_default(monkeypatch, backend, engine):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")

    def fake(run_id, n, busy=None, harness=None, policy=None):
        del run_id, n, busy, harness, policy

    monkeypatch.setattr(dispatcher, "dispatch", fake)
    agent = _agent()
    monkeypatch.setattr(agent_service.httpx, "post", _forward(agent))
    assert backend.post("/api/dispatches", json={"n": 3}).status_code == 202
    saved = _wait(backend, "finished")
    assert saved["model"] == "openrouter/free"
    assert saved["reasoning"] == "default"
