"""The AgentCore app: ready once, then one payload at a time."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from agent import entrypoint, graph

ROOT = Path(__file__).resolve().parents[2]


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {os.environ['UNDERCOVER_API_KEY']}"}


def _client() -> TestClient:
    entrypoint._ready["done"] = False
    entrypoint._turn["running"] = False
    entrypoint._turn["what"] = ""
    return TestClient(entrypoint.app)


def test_importing_the_entrypoint_opens_nothing():
    script = """
import agent.graph as graph
seen = []

def opened(*args, **kwargs):
    seen.append("pool")

graph._pool = opened
graph.checkpointer = opened

import bedrock_agentcore.identity.auth as auth
created = []

class Spy:
    def __init__(self, *args, **kwargs):
        created.append("client")

    def get_api_key(self, **kwargs):
        created.append("fetch")

auth.IdentityClient = Spy

import agent.entrypoint as entrypoint
assert seen == [], seen
assert created == [], created
assert entrypoint._ready["done"] is False
"""
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_runtime_fetches_each_credential_once(monkeypatch):
    fetched: list[str] = []
    seeds: list[object] = []

    def stand_in(*, provider_name: str, into: str = "api_key"):
        def decorator(func):
            def wrapper(*args, **kwargs):
                fetched.append(provider_name)
                kwargs[into] = f"secret-{provider_name}"
                return func(*args, **kwargs)

            return wrapper

        return decorator

    monkeypatch.setattr(entrypoint, "requires_api_key", stand_in)
    monkeypatch.setattr(entrypoint.random, "seed", seeds.append)
    monkeypatch.setattr(entrypoint, "_stop_leftovers", lambda: None)
    monkeypatch.setattr(graph, "checkpointer", lambda: None)
    monkeypatch.setenv("AGENTCORE_CREDENTIAL_OPENROUTER_API_KEY_NAME", "openrouter")
    monkeypatch.setenv("AGENTCORE_CREDENTIAL_UNDERCOVER_API_KEY_NAME", "agent-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "restore-me")
    monkeypatch.setenv("DATABASE_URL", "restore-me")
    client = _client()
    first = client.post("/invocations", json={"operation": "health"})
    assert first.json() == {"healthy": True}
    assert fetched == ["openrouter", "agent-key"]
    assert os.environ["OPENROUTER_API_KEY"] == "secret-openrouter"
    assert os.environ["UNDERCOVER_API_KEY"] == "secret-agent-key"
    assert len(seeds) == 1
    again = client.post("/invocations", json={"operation": "health"})
    assert again.json() == {"healthy": True}
    assert fetched == ["openrouter", "agent-key"]
    assert len(seeds) == 1


def test_a_failed_ready_is_tried_again(monkeypatch):
    calls = {"n": 0}

    def pool():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("pool down")

    monkeypatch.setattr(graph, "checkpointer", pool)
    monkeypatch.setattr(entrypoint, "_stop_leftovers", lambda: None)
    client = _client()
    failed = client.post("/invocations", json={"operation": "health"})
    assert failed.status_code == 500
    assert failed.json()["error"] == "pool down"
    ready = client.post("/invocations", json={"operation": "health"})
    assert ready.json() == {"healthy": True}
    assert calls["n"] == 2


def test_operations_accept_refuse_and_name_a_bad_input(monkeypatch):
    monkeypatch.setattr(entrypoint, "_ensure_ready", lambda: None)
    monkeypatch.setattr(
        entrypoint, "_load_claim", lambda claim_id: {"claim_id": claim_id}
    )
    monkeypatch.setattr(graph, "is_paused", lambda claim: True)
    monkeypatch.setattr(entrypoint, "_work", lambda claim_id: None)
    monkeypatch.setattr(entrypoint, "_resume_claim", lambda claim_id: None)
    monkeypatch.setattr(entrypoint, "_create_run", lambda *args: "run-stub")
    monkeypatch.setattr(entrypoint, "_work_run", lambda *args: None)
    monkeypatch.setattr(entrypoint, "_round", lambda handler_id: None)
    monkeypatch.setattr(entrypoint, "_resume", lambda *args: None)
    real_turn = entrypoint._claim_turn
    monkeypatch.setattr(entrypoint, "_claim_turn", lambda what: True)
    client = _client()
    payloads = [
        {"operation": "run_claim", "claim_id": "CLM-1001"},
        {"operation": "resume_claim", "claim_id": "CLM-1001"},
        {"operation": "start_dispatch", "n": 3},
        {
            "operation": "start_evaluation",
            "n": 5,
            "set_name": "held_out",
            "scope": "tiny",
        },
        {"operation": "start_round", "handler_id": "HND-01"},
        {
            "operation": "approve_proposal",
            "round_id": "round-1",
            "handler_id": "HND-01",
        },
        {
            "operation": "reject_proposal",
            "round_id": "round-1",
            "handler_id": "HND-01",
            "reason": "Too generous.",
        },
        {"operation": "stop_round", "round_id": "round-1"},
    ]
    for payload in payloads:
        accepted = client.post("/invocations", json=payload, headers=_headers())
        body = accepted.json()
        if payload["operation"] in {"start_dispatch", "start_evaluation"}:
            assert body == {"accepted": True, "run_id": "run-stub"}, payload
        else:
            assert body == {"accepted": True}, payload
    for _ in range(50):
        if entrypoint.app.get_async_task_info()["active_count"] == 0:
            break
        time.sleep(0.01)
    entrypoint._turn["running"] = True
    entrypoint._turn["what"] = "dispatch"
    monkeypatch.setattr(entrypoint, "_claim_turn", real_turn)
    refused = client.post(
        "/invocations",
        json={"operation": "start_dispatch", "n": 3},
        headers=_headers(),
    )
    assert refused.json() == {"refused": "A dispatch is already going."}
    entrypoint._release_turn()
    missing = client.post(
        "/invocations", json={"operation": "start_dispatch"}, headers=_headers()
    )
    assert missing.status_code == 400
    assert missing.json()["error"] == "n is missing"
    unknown = client.post(
        "/invocations", json={"operation": "retire"}, headers=_headers()
    )
    assert unknown.status_code == 400
    assert "Unknown operation" in unknown.json()["error"]


def test_ping_is_busy_while_work_is_going_and_healthy_after_it_fails(monkeypatch):
    monkeypatch.setattr(entrypoint, "_ensure_ready", lambda: None)
    gate = threading.Event()

    def hold(claim_id: str) -> tuple[str, str]:
        assert gate.wait(2)
        return "ok", "done"

    monkeypatch.setattr(graph, "work", hold)
    client = _client()
    accepted = client.post(
        "/invocations",
        json={"operation": "run_claim", "claim_id": "CLM-1001"},
        headers=_headers(),
    )
    assert accepted.json()["accepted"] is True
    assert client.get("/ping").json()["status"] == "HealthyBusy"
    gate.set()
    for _ in range(100):
        if client.get("/ping").json()["status"] == "Healthy":
            break
        time.sleep(0.01)
    assert client.get("/ping").json()["status"] == "Healthy"

    def fail(claim_id: str) -> tuple[str, str]:
        raise RuntimeError("boom")

    monkeypatch.setattr(graph, "work", fail)
    client.post(
        "/invocations",
        json={"operation": "run_claim", "claim_id": "CLM-1004"},
        headers=_headers(),
    )
    for _ in range(100):
        if entrypoint.app.get_async_task_info()["active_count"] == 0:
            break
        time.sleep(0.01)
    assert entrypoint.app.get_async_task_info()["active_count"] == 0
    assert client.get("/ping").json()["status"] == "Healthy"


def test_a_request_without_the_key_is_refused_off_runtime_and_let_through_on_it(
    monkeypatch,
):
    monkeypatch.setattr(entrypoint, "_ensure_ready", lambda: None)
    monkeypatch.setattr(entrypoint, "_work", lambda claim_id: None)
    client = _client()
    missing = client.post(
        "/invocations", json={"operation": "run_claim", "claim_id": "CLM-1001"}
    )
    assert missing.status_code == 401
    assert missing.json()["error"] == "A valid API key is required."
    health = client.post("/invocations", json={"operation": "health"})
    assert health.status_code == 200
    assert health.json() == {"healthy": True}

    monkeypatch.setenv("AGENTCORE_CREDENTIAL_OPENROUTER_API_KEY_NAME", "openrouter")
    monkeypatch.setattr(entrypoint, "_ensure_ready", lambda: None)
    allowed = client.post(
        "/invocations", json={"operation": "run_claim", "claim_id": "CLM-1001"}
    )
    assert allowed.json()["accepted"] is True
